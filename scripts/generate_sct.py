"""Generate a synthetic CT (sCT) from a planning CT (pCT) the way the HackFJFI Task 3 sCTs were made,
and store the complete ground truth needed to score a validation pipeline against it.

Model reverse-engineered from the 5 provided pairs (Demons recovery of the warp):
  * a smooth, non-rigid 3D displacement confined to ONE organ (lungs, liver, bowel or jaw),
    peak 4-9 mm, mean 2-4 mm inside the organ, fading out softly at the organ border;
  * no global rigid offset and no HU change;
  * pCT resampled with LINEAR interpolation, pull convention: sCT(x) = pCT(x + u(x));
  * everything outside a box around the warped region set to exactly -1000 HU;
  * stored as int16 DICOM with rescale intercept 0 / slope 1 and new UIDs.
On top of that this generator can warp SEVERAL organs at once (each with its own random field and peak)
and add an optional small global rigid offset, to make a more varied test set.

Organs: `lungs` is segmented here with thresholds. All other organ groups (see ORGAN_GROUPS) come from
TotalSegmentator masks cached by scripts/segment_organs.py in data_synthetic/_segmentations/<PatientID>/.

The pCT is NOT copied: the output links to it by TCIA identifiers, a repo-relative path and a pixel checksum.

Usage (from the repo root):
  python scripts/generate_sct.py <pCT DICOM folder> [out_root] [--organs liver,stomach] [--max-mm 6,8]
         [--sigma-mm 30] [--soft-edge-mm 5] [--margin-mm 40] [--rigid-mm 0] [--rigid-deg 0]
         [--scenario NAME] [--seed 11]
  out_root defaults to asg-3/data_synthetic (git-ignored except its README.md).

Writes <out_root>/[<scenario>/]<patient>_<organs>_seed<seed>/ :
  sCT/                                     the sCT DICOM series (same voxel grid as the pCT)
  ground_truth/displacement_field.mha      d: sCT point x -> pCT point x + d(x)  (mm, LPS, coarse grid; TOTAL
                                           transform = optional global rigid followed by the organ warp)
  ground_truth/displacement_field_inverse.mha  v: pCT point y -> sCT point y + v(y)
  ground_truth/organ_deformation_field.mha only with a rigid offset: the organ warp alone, u (pCT frame)
  ground_truth/organ_mask.nii.gz           warped organs, label k = organs[k-1] (pCT grid)
  ground_truth/changed_region_mask.nii.gz  voxels deformed by > 0.5 mm by the organ warp, inside the box (pCT grid)
  metadata.json                            source link, generation parameters, ground truth, reference metrics
  preview.png                              pCT / sCT / difference / |u|
See data_synthetic/README.md for how to use the ground truth.
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import time
import uuid

import numpy as np
import SimpleITK as sitk
from scipy import ndimage as ndi

GENERATOR_VERSION = "2.0"  # 2.0: any organ group, several organs, optional rigid offset, auto soft edge
CHANGED_THRESHOLD_MM = 0.5
BODY_HU = -500
MIN_JACOBIAN = 0.3       # soft edge is widened until the warp stays at least this far from folding
MIN_ORGAN_ML = 10.0      # an organ smaller than this in the scan counts as "not in the field of view"

# organ group -> TotalSegmentator class names ("lungs" is segmented here with thresholds)
ORGAN_GROUPS = {
    "lungs": None,
    "liver": ["liver"],
    "bowel": ["colon", "small_bowel", "duodenum"],
    "stomach": ["stomach"],
    "heart": ["heart"],
    "kidneys": ["kidney_left", "kidney_right"],
    "spleen": ["spleen"],
    "bladder": ["urinary_bladder"],
    "jaw": ["mandible"],
}


# ----------------------------------------------------------------------------------------------- io helpers
def series_files(folder):
    ids = sitk.ImageSeriesReader.GetGDCMSeriesIDs(folder)
    return [n for n in sitk.ImageSeriesReader.GetGDCMSeriesFileNames(folder, ids[0])
            if not os.path.basename(n).startswith("._")]


def dicom_tags(path, tags):
    r = sitk.ImageFileReader(); r.SetFileName(path); r.ReadImageInformation()
    return {name: (r.GetMetaData(t).strip() if r.HasMetaDataKey(t) else None) for name, t in tags.items()}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_array(a):
    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()


def find_repo_root(path):
    p = os.path.abspath(path)
    while True:
        if os.path.isdir(os.path.join(p, ".git")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


def grid_info(img):
    return dict(size_xyz=list(img.GetSize()), spacing_xyz_mm=[round(v, 7) for v in img.GetSpacing()],
                origin_xyz_mm=[round(v, 4) for v in img.GetOrigin()], direction=[round(v, 6) for v in img.GetDirection()])


def floats(text):
    return [float(v) for v in str(text).split(",") if v.strip()]


# ----------------------------------------------------------------------------------------------- organs
def body_mask(hu):
    """Patient body (z, y, x): largest 3D component of HU > -500, holes filled per slice.
    The opening detaches the couch and blankets, so their enclosed air is not inside the body."""
    b = ndi.binary_opening(hu > -500, structure=np.ones((1, 3, 3)))
    lab, n = ndi.label(b)
    if n == 0:
        raise RuntimeError("no body found")
    body = lab == (np.argmax(ndi.sum(b, lab, index=np.arange(1, n + 1))) + 1)
    for z in range(body.shape[0]):
        body[z] = ndi.binary_fill_holes(body[z])
    return body


def segment_lungs(hu, pixel_area_mm2, max_hole_mm2=1000.0):
    """Lungs (incl. vessels) from a CT array (z, y, x) using thresholds + connected components.
    Only air inside the body counts (excludes the hollow couch); only small holes are filled
    (vessels, airway walls), never the mediastinum between the two lungs."""
    inner = (hu < -400) & body_mask(hu)
    lab, n = ndi.label(inner)
    if n == 0:
        raise RuntimeError("no internal air found - is this a chest CT?")
    sizes = ndi.sum(inner, lab, index=np.arange(1, n + 1))
    order = np.argsort(sizes)[::-1]  # largest first: the lungs (often joined via the trachea), not bowel gas
    keep = [l + 1 for l in order[:2] if sizes[l] >= 0.1 * sizes.max()]
    lungs = np.isin(lab, keep)
    lungs = ndi.binary_closing(lungs, structure=np.ones((1, 5, 5)), iterations=2)
    max_hole_px = max_hole_mm2 / pixel_area_mm2
    for z in range(lungs.shape[0]):
        holes = ndi.binary_fill_holes(lungs[z]) & ~lungs[z]
        hl, hn = ndi.label(holes)
        if hn:
            hs = ndi.sum(holes, hl, index=np.arange(1, hn + 1))
            lungs[z] |= np.isin(hl, np.nonzero(hs < max_hole_px)[0] + 1)
    return lungs


def organ_mask(name, hu, pct, seg_dir):
    """Boolean mask (z, y, x) on the pCT grid for an organ group, and a text describing its source."""
    sp = np.array(pct.GetSpacing())
    if name == "lungs":
        m = segment_lungs(hu, sp[0] * sp[1])
        litres = m.sum() * np.prod(sp) / 1e6
        if not 1.0 <= litres <= 9.0:  # adult lungs are ~2-7 L; anything else is a segmentation failure
            raise SystemExit(f"implausible lung volume {litres:.2f} L - lung segmentation failed")
        return m, ("thresholds: HU < -400 inside the body mask (couch excluded), 2 largest components, closed, "
                   "holes < 1000 mm^2 filled (vessels; mediastinum stays out)")
    if name not in ORGAN_GROUPS:
        raise SystemExit(f"unknown organ '{name}'; choose from {', '.join(ORGAN_GROUPS)}")
    m = np.zeros(hu.shape, bool)
    for cls in ORGAN_GROUPS[name]:
        path = os.path.join(seg_dir, f"{cls}.nii.gz")
        if not os.path.exists(path):
            raise SystemExit(f"missing {path}: run scripts/segment_organs.py for this patient first")
        seg = sitk.ReadImage(path)
        seg = sitk.Resample(seg, pct, sitk.Transform(), sitk.sitkNearestNeighbor, 0, sitk.sitkUInt8)
        m |= sitk.GetArrayFromImage(seg) > 0
    ml = m.sum() * np.prod(sp) / 1e3
    if ml < MIN_ORGAN_ML:
        raise SystemExit(f"organ '{name}' is only {ml:.1f} mL in this scan (not in the field of view?)")
    return m, f"TotalSegmentator (fast) classes: {', '.join(ORGAN_GROUPS[name])}"


# ----------------------------------------------------------------------------------------------- fields
def make_field(mask_coarse, spacing_zyx, sigma_mm, max_mm, soft_edge_mm, seed):
    """Smooth random 3D field (components x, y, z in mm) multiplied by a softened organ mask.
    The same seed gives the same noise, so only the edge softness changes between retries."""
    rng = np.random.default_rng(seed)
    sig_vox = [sigma_mm / s for s in spacing_zyx]
    comps = []
    for _ in range(3):
        n = ndi.gaussian_filter(rng.standard_normal(mask_coarse.shape).astype(np.float32), sig_vox, mode="nearest")
        comps.append(n / n.std())
    soft = ndi.gaussian_filter(mask_coarse.astype(np.float32), [soft_edge_mm / s for s in spacing_zyx])
    u = np.stack(comps, -1) * soft[..., None]
    u *= max_mm / np.linalg.norm(u, axis=-1).max()
    return u  # (z, y, x, 3), components ordered (x, y, z)


def min_jacobian(u, spacing_zyx):
    """Smallest Jacobian determinant of x -> x + u(x); must stay > 0 (no folding)."""
    J = np.empty(u.shape[:3] + (3, 3), np.float32)
    axes = (2, 1, 0)
    for i in range(3):
        for j in range(3):
            J[..., i, j] = np.gradient(u[..., i], spacing_zyx[axes[j]], axis=axes[j]) + (i == j)
    return float(np.linalg.det(J).min())


def physical_points(img, idx_zyx):
    """Voxel indices (N, 3) in z, y, x order -> LPS points (N, 3) in mm."""
    ijk = idx_zyx[:, ::-1].astype(np.float64) * np.array(img.GetSpacing())
    D = np.array(img.GetDirection()).reshape(3, 3)
    return ijk @ D.T + np.array(img.GetOrigin())


def rigid_fit(src, dst):
    """Kabsch: rotation R and translation t minimising |R src + t - dst|."""
    cs, cd = src.mean(0), dst.mean(0)
    H = (src - cs).T @ (dst - cd)
    U_, _, Vt = np.linalg.svd(H)
    S = np.diag([1, 1, np.sign(np.linalg.det(Vt.T @ U_.T))])
    R = Vt.T @ S @ U_.T
    return R, cd - R @ cs


def euler_transform(R, t, center):
    """sitk.Euler3DTransform for x -> R x + t, parameterised around `center`."""
    T = sitk.Euler3DTransform()
    T.SetCenter([float(c) for c in center])
    T.SetMatrix([float(v) for v in np.asarray(R).ravel()])
    T.SetTranslation([float(v) for v in (np.asarray(R) @ center + t - center)])
    return T


def as_euler(T):
    """Any rigid sitk transform (Euler/Versor, possibly from GetInverse) -> Euler3DTransform."""
    for cls in (sitk.Euler3DTransform, sitk.VersorRigid3DTransform):
        try:
            T = cls(T)  # downcast a generic sitk.Transform (e.g. from GetInverse)
            break
        except (RuntimeError, TypeError):
            continue
    e = sitk.Euler3DTransform()
    e.SetCenter(T.GetCenter()); e.SetMatrix(T.GetMatrix()); e.SetTranslation(T.GetTranslation())
    return e


def describe_rigid(T):
    T = as_euler(T)
    M = np.eye(4); M[:3, :3] = np.array(T.GetMatrix()).reshape(3, 3)
    c, tr = np.array(T.GetCenter()), np.array(T.GetTranslation())
    M[:3, 3] = tr + c - M[:3, :3] @ c
    return dict(sitk_class="Euler3DTransform", center_mm=[round(v, 3) for v in c],
                angles_rad_xyz=[round(v, 6) for v in (T.GetAngleX(), T.GetAngleY(), T.GetAngleZ())],
                angles_deg_xyz=[round(float(np.degrees(v)), 4) for v in (T.GetAngleX(), T.GetAngleY(), T.GetAngleZ())],
                translation_mm=[round(v, 4) for v in tr],
                matrix_4x4=[[round(float(v), 7) for v in row] for row in M])


def diff_stats(a, b, mask):
    d = (a.astype(np.float64) - b)[mask]
    if d.size == 0:
        return None
    return dict(n_voxels=int(d.size), mae_hu=round(float(np.abs(d).mean()), 3), me_hu=round(float(d.mean()), 3),
                sd_hu=round(float(d.std()), 3), rmse_hu=round(float(np.sqrt((d ** 2).mean())), 3),
                max_abs_hu=round(float(np.abs(d).max()), 1))


def vec_image(arr, ref):
    img = sitk.GetImageFromArray(arr.astype(np.float64), isVector=True)
    img.CopyInformation(ref)
    return img


# ----------------------------------------------------------------------------------------------- dicom out
def write_dicom_series(img, folder, patient_id, description, derivation, comments):
    os.makedirs(folder, exist_ok=True)
    uid = lambda: f"2.25.{uuid.uuid4().int}"
    study, series, frame = uid(), uid(), uid()
    today, now = time.strftime("%Y%m%d"), time.strftime("%H%M%S")
    direction = img.GetDirection()
    common = {
        "0008|0060": "CT", "0008|0016": "1.2.840.10008.5.1.4.1.1.2", "0008|0008": "DERIVED\\SECONDARY\\AXIAL",
        "0008|0020": today, "0008|0030": now, "0008|0021": today, "0008|0031": now,
        "0008|103e": description[:64], "0008|0070": "Synthetic (generate_sct.py)",
        "0008|2111": derivation[:1024], "0020|4000": comments[:10240],
        "0010|0010": patient_id, "0010|0020": patient_id[:64], "0018|5100": "HFS",
        "0020|000d": study, "0020|000e": series, "0020|0052": frame,
        "0020|0037": "\\".join(f"{v:.6f}" for v in direction[0:3] + direction[3:6]),
        "0018|0050": f"{img.GetSpacing()[2]:g}", "0028|1052": "0", "0028|1053": "1",
    }
    writer = sitk.ImageFileWriter()
    writer.KeepOriginalImageUIDOn()
    for k in range(img.GetDepth()):
        sl = img[:, :, k]
        for tag, val in common.items():
            sl.SetMetaData(tag, val)
        sl.SetMetaData("0008|0018", uid())
        sl.SetMetaData("0020|0013", str(k + 1))
        pos = img.TransformIndexToPhysicalPoint((0, 0, k))
        sl.SetMetaData("0020|0032", "\\".join(f"{v:.4f}" for v in pos))
        sl.SetMetaData("0020|1041", f"{pos[2]:.4f}")
        writer.SetFileName(os.path.join(folder, f"CT_{k + 1:04d}.dcm"))
        writer.Execute(sl)
    return dict(study_instance_uid=study, series_instance_uid=series, frame_of_reference_uid=frame)


def save_preview(path, P, S, mag_full, sp_zyx, title):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    pk = np.unravel_index(np.argmax(mag_full), mag_full.shape)
    asp = sp_zyx[0] / sp_zyx[1]
    fig, ax = plt.subplots(2, 4, figsize=(20, 10))
    kw = dict(cmap="gray", vmin=-1000, vmax=1000)
    for row, (sel, a) in enumerate(((lambda v: v[pk[0]], 1), (lambda v: v[:, pk[1], :], asp))):
        o = "upper" if row == 0 else "lower"
        ax[row, 0].imshow(sel(P), aspect=a, origin=o, **kw); ax[row, 0].set_title("pCT")
        ax[row, 1].imshow(sel(S), aspect=a, origin=o, **kw); ax[row, 1].set_title("sCT")
        ax[row, 2].imshow(sel(S) - sel(P), aspect=a, origin=o, cmap="RdBu_r", vmin=-500, vmax=500); ax[row, 2].set_title("sCT - pCT [HU]")
        im = ax[row, 3].imshow(sel(mag_full), aspect=a, origin=o, cmap="magma"); ax[row, 3].set_title("organ warp |u| [mm]")
        plt.colorbar(im, ax=ax[row, 3], fraction=0.04)
    for a_ in ax.ravel():
        a_.axis("off")
    fig.suptitle(title); plt.tight_layout(); plt.savefig(path, dpi=60); plt.close(fig)
    return True


# ----------------------------------------------------------------------------------------------- main
def main():
    asg3_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "asg-3")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pct_dir")
    ap.add_argument("out_root", nargs="?", default=os.path.join(asg3_dir, "data_synthetic"))
    ap.add_argument("--organs", default="lungs", help=f"comma list from: {', '.join(ORGAN_GROUPS)}")
    ap.add_argument("--max-mm", default="8", help="peak displacement per organ (one value, or one per organ)")
    ap.add_argument("--sigma-mm", type=float, default=30.0, help="smoothness of the random field")
    ap.add_argument("--soft-edge-mm", type=float, default=5.0, help="Gaussian softening of the organ mask (start value)")
    ap.add_argument("--margin-mm", type=float, default=40.0, help="crop-box margin around the warped organs")
    ap.add_argument("--rigid-mm", type=float, default=0.0, help="global rigid translation magnitude (random direction)")
    ap.add_argument("--rigid-deg", type=float, default=0.0, help="global rigid rotation angle (random axis)")
    ap.add_argument("--scenario", default="", help="subfolder of out_root to write into")
    ap.add_argument("--seg-dir", default=None, help="TotalSegmentator masks (default data_synthetic/_segmentations/<PatientID>)")
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    t0 = time.time()
    organs = [o.strip() for o in a.organs.split(",") if o.strip()]
    peaks = floats(a.max_mm)
    peaks = peaks * len(organs) if len(peaks) == 1 else peaks
    if len(peaks) != len(organs):
        raise SystemExit("--max-mm needs one value or one per organ")

    # ---- source pCT and its identity (this is the link; the pCT itself is not copied)
    files = series_files(a.pct_dir)
    pct = sitk.ReadImage(files, sitk.sitkInt16)
    hu = sitk.GetArrayFromImage(pct)                       # (z, y, x)
    sp_xyz = np.array(pct.GetSpacing()); sp_zyx = sp_xyz[::-1]
    tags = dicom_tags(files[0], {"patient_id": "0010|0020", "study_instance_uid": "0020|000d",
                                 "series_instance_uid": "0020|000e", "frame_of_reference_uid": "0020|0052"})
    collection_root = os.path.dirname(os.path.dirname(os.path.abspath(a.pct_dir)))
    index_path = os.path.join(collection_root, "series_index.json")
    collection = dict(name="NSCLC-Radiomics-Interobserver1", doi="https://doi.org/10.7937/tcia.2019.cwvlpd26",
                      license="CC BY-NC 3.0", archive="The Cancer Imaging Archive (TCIA)")
    if os.path.exists(index_path):
        with open(index_path) as f:
            for s in json.load(f):
                if s.get("SeriesInstanceUID") == tags["series_instance_uid"]:
                    collection.update(name=s.get("Collection", collection["name"]),
                                      license=s.get("LicenseName", collection["license"]))
    repo = find_repo_root(a.pct_dir)
    pct_link = dict(
        collection=collection, **tags,
        path_in_collection=os.path.relpath(os.path.abspath(a.pct_dir), collection_root).replace("\\", "/"),
        repo_relative_path=os.path.relpath(os.path.abspath(a.pct_dir), repo).replace("\\", "/") if repo else None,
        download_doc="asg-3/EXTERNAL_DATASET.md (python asg-3/download_tcia_interobserver.py)",
        n_slices=len(files), grid=grid_info(pct), pixel_sha256_int16_zyx=sha256_array(hu),
    )
    pid = tags["patient_id"]
    seg_dir = a.seg_dir or os.path.join(asg3_dir, "data_synthetic", "_segmentations", pid)
    sct_id = f"{pid}_{'+'.join(organs)}_seed{a.seed}"
    out_dir = os.path.join(a.out_root, a.scenario, sct_id) if a.scenario else os.path.join(a.out_root, sct_id)
    gt_dir = os.path.join(out_dir, "ground_truth")

    # ---- organ masks and the organ warp u (pCT frame; coarse grid 4x in-plane, the transform interpolates it)
    coarse_ref = sitk.Shrink(pct, (4, 4, 1))
    csp_zyx = np.array(coarse_ref.GetSpacing())[::-1]
    labels = np.zeros(hu.shape, np.uint8)
    u = np.zeros(sitk.GetArrayViewFromImage(coarse_ref).shape + (3,), np.float64)
    organ_info = []
    for k, (name, peak) in enumerate(zip(organs, peaks)):
        mask, source = organ_mask(name, hu, pct, seg_dir)
        labels[mask & (labels == 0)] = k + 1
        m_img = sitk.GetImageFromArray(mask.astype(np.uint8)); m_img.CopyInformation(pct)
        m_c = sitk.GetArrayFromImage(sitk.Resample(m_img, coarse_ref, sitk.Transform(), sitk.sitkNearestNeighbor)) > 0
        edge = a.soft_edge_mm
        for _ in range(10):
            u_k = make_field(m_c, csp_zyx, a.sigma_mm, peak, edge, [a.seed, k])
            if min_jacobian(u + u_k, csp_zyx) >= MIN_JACOBIAN:
                break
            edge *= 1.3
        else:
            raise SystemExit(f"could not keep the {name} warp fold-free; lower --max-mm")
        u += u_k
        pk_k = np.unravel_index(np.argmax(np.linalg.norm(u_k, axis=-1)), u_k.shape[:3])
        organ_info.append(dict(label=k + 1, organ=name, segmentation=source,
                               volume_ml=round(float(mask.sum() * np.prod(sp_xyz) / 1e3), 1),
                               max_mm=peak, soft_edge_mm_requested=a.soft_edge_mm, soft_edge_mm_used=round(edge, 2),
                               peak_point_mm=[round(v, 2) for v in physical_points(coarse_ref, np.array([pk_k]))[0]]))
    jmin = min_jacobian(u, csp_zyx)
    u_img = vec_image(u, coarse_ref)
    T_u = sitk.DisplacementFieldTransform(sitk.Image(u_img))

    # ---- optional global rigid offset A (sCT point -> pCT-frame point); total transform T = (Id + u) o A
    rr = np.random.default_rng([a.seed, 999])
    rigid = a.rigid_mm > 0 or a.rigid_deg > 0
    A = sitk.VersorRigid3DTransform()
    body_c = physical_points(pct, np.argwhere(body_mask(hu)[::4, ::8, ::8]) * np.array([4, 8, 8])).mean(0)
    A.SetCenter([float(v) for v in body_c])
    if rigid:
        axis = rr.normal(size=3); axis /= np.linalg.norm(axis)
        A.SetRotation([float(v) for v in axis], float(np.radians(a.rigid_deg) * rr.choice([-1, 1])))
        direction = rr.normal(size=3); direction /= np.linalg.norm(direction)
        A.SetTranslation([float(v) for v in direction * a.rigid_mm])
        comp = sitk.CompositeTransform(3)
        comp.AddTransform(T_u)
        comp.AddTransform(A)  # applied first
        p0 = body_c + np.array([10.0, -20.0, 5.0])
        expect = T_u.TransformPoint(A.TransformPoint(p0.tolist()))
        assert np.allclose(comp.TransformPoint(p0.tolist()), expect, atol=1e-6), "composite order"
        dfield = sitk.TransformToDisplacementField(comp, sitk.sitkVectorFloat64, coarse_ref.GetSize(),
                                                   coarse_ref.GetOrigin(), coarse_ref.GetSpacing(),
                                                   coarse_ref.GetDirection())
    else:
        dfield = sitk.Image(u_img)
    d = sitk.GetArrayFromImage(dfield)
    inv_filter = sitk.InvertDisplacementFieldImageFilter()
    inv_filter.SetMaximumNumberOfIterations(50); inv_filter.SetMaxErrorToleranceThreshold(0.01)
    inv_filter.SetMeanErrorToleranceThreshold(1e-4); inv_filter.SetEnforceBoundaryCondition(not rigid)
    field_inv = inv_filter.Execute(dfield)

    # ---- warp: sCT(x) = pCT(x + d(x)), linear; crop box around the warped organs; int16
    sa = np.rint(sitk.GetArrayFromImage(sitk.Resample(pct, pct, sitk.DisplacementFieldTransform(sitk.Image(dfield)),
                                                      sitk.sitkLinear, -1000.0, sitk.sitkFloat32))).astype(np.int16)
    z, y, x = np.nonzero(labels)
    mz, my, mx = (int(np.ceil(a.margin_mm / s)) for s in sp_zyx)
    lo = [max(int(z.min()) - mz, 0), max(int(y.min()) - my, 0), max(int(x.min()) - mx, 0)]
    hi = [min(int(z.max()) + mz, hu.shape[0] - 1), min(int(y.max()) + my, hu.shape[1] - 1), min(int(x.max()) + mx, hu.shape[2] - 1)]
    box = np.zeros(hu.shape, bool); box[lo[0]:hi[0] + 1, lo[1]:hi[1] + 1, lo[2]:hi[2] + 1] = True
    sa[~box] = -1000
    sct = sitk.GetImageFromArray(sa); sct.CopyInformation(pct)

    # ---- deformed region (organ warp only) on the full grid
    mag_c = sitk.GetImageFromArray(np.linalg.norm(u, axis=-1).astype(np.float32)); mag_c.CopyInformation(coarse_ref)
    mag = sitk.GetArrayFromImage(sitk.Resample(mag_c, pct, sitk.Transform(), sitk.sitkLinear, 0.0))
    changed = (mag > CHANGED_THRESHOLD_MM) & box
    body = box & ((hu > BODY_HU) | (sa > BODY_HU))
    cz, cy, cx = np.nonzero(changed)
    ch_lo, ch_hi = [int(cz.min()), int(cy.min()), int(cx.min())], [int(cz.max()), int(cy.max()), int(cx.max())]

    # ---- best rigid approximation of the TOTAL transform inside the deformed region
    cidx = np.argwhere(np.linalg.norm(u, axis=-1) > CHANGED_THRESHOLD_MM)
    pts = physical_points(coarse_ref, cidx)
    tgt = pts + d[tuple(cidx.T)]
    R, t = rigid_fit(pts, tgt)                              # sCT point -> pCT point
    T_s2p = euler_transform(R, t, pts.mean(0))
    T_p2s = as_euler(T_s2p.GetInverse())                    # pCT point -> sCT point (fixed=pCT, moving=sCT)
    res_rigid = np.linalg.norm(pts @ R.T + t - tgt, axis=1)

    # ---- reference metrics on the pCT grid (sCT mapped into pCT space)
    sct_f = sitk.Cast(sct, sitk.sitkFloat32)
    resample = lambda T: sitk.GetArrayFromImage(sitk.Resample(sct_f, pct, T, sitk.sitkLinear, -1000.0))
    inner_box = ndi.binary_erosion(box, iterations=3)       # avoid box-border resampling effects
    def stats(arr):
        return dict(sct_box_body=diff_stats(arr, hu, body & inner_box),
                    changed_region_body=diff_stats(arr, hu, changed & body & inner_box))
    reference = dict(
        description="HU difference (sCT - pCT) evaluated on the pCT grid after mapping the sCT into pCT space. "
                    "'no_registration' = raw pair; 'true_global_rigid' (only with a rigid offset) = the applied "
                    "rigid offset undone; 'ideal_rigid' = best rigid fit of the true transform over the deformed "
                    "region, applied to the whole sCT (small rotations resample everything across the 5 mm slices, "
                    "which costs HU accuracy); 'perfect_inverse_warp' = true inverse field applied: the floor set by "
                    "linear interpolation alone. Body = HU > -500 in pCT or sCT; box border (3 voxels) excluded.",
        no_registration=stats(sa), ideal_rigid=stats(resample(T_p2s)),
        perfect_inverse_warp=stats(resample(sitk.DisplacementFieldTransform(sitk.Image(field_inv)))))
    if rigid:
        reference["true_global_rigid"] = stats(resample(A.GetInverse()))

    # ---- write sCT + ground truth
    os.makedirs(gt_dir, exist_ok=True)
    org_txt = "+".join(f"{o['organ']} {o['max_mm']:g}mm" for o in organ_info)
    rig_txt = f", rigid {a.rigid_mm:g} mm / {a.rigid_deg:g} deg" if rigid else ""
    derivation = (f"Synthetic CT derived from {collection['name']} patient {pid}, series "
                  f"{tags['series_instance_uid']}: warped {org_txt} (sigma {a.sigma_mm:g} mm{rig_txt}, seed {a.seed}), "
                  f"linear interpolation, cropped. Generator generate_sct.py v{GENERATOR_VERSION}.")
    sct_uids = write_dicom_series(sct, os.path.join(out_dir, "sCT"), sct_id, f"Synthetic CT - {org_txt}",
                                  derivation, f"Source pCT: {pct_link['path_in_collection']}. Ground truth in metadata.json.")
    sitk.WriteImage(dfield, os.path.join(gt_dir, "displacement_field.mha"), useCompression=True)
    sitk.WriteImage(field_inv, os.path.join(gt_dir, "displacement_field_inverse.mha"), useCompression=True)
    if rigid:
        sitk.WriteImage(u_img, os.path.join(gt_dir, "organ_deformation_field.mha"), useCompression=True)
    lab_img = sitk.GetImageFromArray(labels); lab_img.CopyInformation(pct)
    sitk.WriteImage(lab_img, os.path.join(gt_dir, "organ_mask.nii.gz"), useCompression=True)
    ch_img = sitk.GetImageFromArray(changed.astype(np.uint8)); ch_img.CopyInformation(pct)
    sitk.WriteImage(ch_img, os.path.join(gt_dir, "changed_region_mask.nii.gz"), useCompression=True)
    has_preview = save_preview(os.path.join(out_dir, "preview.png"), hu, sa, mag, sp_zyx, f"{a.scenario}/{sct_id}")

    # ---- self-check: re-applying the stored field to the pCT reproduces the stored sCT
    f_back = sitk.ReadImage(os.path.join(gt_dir, "displacement_field.mha"))
    re = np.rint(sitk.GetArrayFromImage(sitk.Resample(pct, pct, sitk.DisplacementFieldTransform(f_back),
                                                      sitk.sitkLinear, -1000.0, sitk.sitkFloat32))).astype(np.int16)
    re[~box] = -1000
    s_back = sitk.GetArrayFromImage(sitk.ReadImage(series_files(os.path.join(out_dir, "sCT")), sitk.sitkInt16))
    inv_check = inv_filter.GetMeanErrorNorm(), inv_filter.GetMaxErrorNorm()

    vox_mm = lambda idx: [round(v, 3) for v in pct.TransformIndexToPhysicalPoint([int(idx[2]), int(idx[1]), int(idx[0])])]
    umag = np.linalg.norm(u, axis=-1)
    pk = np.unravel_index(np.argmax(umag), umag.shape)
    if rigid:
        global_rigid = dict(applied=True,
                            description="The patient was also moved rigidly. Total transform T = (Id + u) o A: a point x "
                                        "in the sCT maps to A(x) in the pCT frame, then the organ warp u applies.",
                            sct_to_pct=describe_rigid(A), fixed_pct_to_moving_sct=describe_rigid(A.GetInverse()),
                            translation_magnitude_mm=a.rigid_mm, rotation_deg=a.rigid_deg)
    else:
        global_rigid = dict(applied=False, value="identity (no rigid offset applied)",
                            translation_mm=[0, 0, 0], angles_deg_xyz=[0, 0, 0])
    meta = dict(
        sct_id=sct_id,
        scenario=a.scenario or None,
        created=datetime.datetime.now().isoformat(timespec="seconds"),
        source_pct=pct_link,
        sct=dict(dicom_dir="sCT", n_slices=int(sa.shape[0]), patient_id=sct_id, **sct_uids,
                 storage="int16 HU, RescaleIntercept 0, RescaleSlope 1", grid="identical to source_pct.grid",
                 pixel_sha256_int16_zyx=sha256_array(sa)),
        generation=dict(
            generator="generate_sct.py", generator_version=GENERATOR_VERSION,
            generator_sha256=sha256_file(os.path.abspath(__file__)), seed=a.seed,
            organs=organ_info,
            field_model="per organ: Gaussian-smoothed white noise per component x soft organ mask, scaled to that "
                        "organ's max_mm; organ fields are summed",
            sigma_mm=a.sigma_mm, margin_mm=a.margin_mm, rigid_mm=a.rigid_mm, rigid_deg=a.rigid_deg,
            min_jacobian_target=MIN_JACOBIAN,
            field_grid="pCT grid shrunk 4x in x and y (z unchanged)", interpolation="linear",
            hu_changes="none (geometric warp only, then rounding to integer HU)",
            software=dict(python=platform.python_version(), numpy=np.__version__, simpleitk=sitk.Version_VersionString()),
            seconds=round(time.time() - t0, 1)),
        ground_truth=dict(
            coordinate_system="DICOM patient coordinates (LPS), millimetres. Vector components ordered (x, y, z).",
            deformation=dict(
                file="ground_truth/displacement_field.mha",
                convention="sCT(x) = pCT(x + d(x)): maps a point x in the sCT to its source point in the pCT "
                           "(global rigid offset, if any, plus the organ warp). Equivalent to sitk.Resample(pCT, pCT, "
                           "sitk.DisplacementFieldTransform(d), sitk.sitkLinear, -1000).",
                inverse_file="ground_truth/displacement_field_inverse.mha",
                inverse_convention="pCT(y) ~ sCT(y + v(y)): maps a point y in the pCT to the sCT. This is the "
                                   "transform a registration with fixed=pCT, moving=sCT should find (SimpleITK convention).",
                inverse_error_mm=dict(mean=round(float(inv_check[0]), 5), max=round(float(inv_check[1]), 5)),
                organ_warp_file="ground_truth/organ_deformation_field.mha" if rigid else "same as file (no rigid offset)",
                grid=grid_info(dfield),
                organ_warp_max_mm=round(float(umag.max()), 3),
                organ_warp_peak_point_mm=[round(v, 2) for v in physical_points(coarse_ref, np.array([pk]))[0]],
                organ_warp_mean_mm_in_changed_region=round(float(umag[umag > CHANGED_THRESHOLD_MM].mean()), 3),
                organ_warp_p95_mm_in_changed_region=round(float(np.percentile(umag[umag > CHANGED_THRESHOLD_MM], 95)), 3),
                total_max_mm=round(float(np.linalg.norm(d, axis=-1).max()), 3),
                min_jacobian_determinant=round(jmin, 4)),
            global_rigid_offset=global_rigid,
            ideal_rigid_for_changed_region=dict(
                description="Least-squares rigid fit of the true total transform over the deformed region (geometric "
                            "optimum; an intensity-based registration need not land exactly here). Residual = the "
                            "non-rigid part no rigid transform can remove.",
                fixed_pct_to_moving_sct=describe_rigid(T_p2s),
                sct_to_pct=describe_rigid(T_s2p),
                residual_after_rigid_mm=dict(mean=round(float(res_rigid.mean()), 3), p95=round(float(np.percentile(res_rigid, 95)), 3),
                                             max=round(float(res_rigid.max()), 3))),
            sct_crop_box=dict(description="Voxels outside are exactly -1000 HU. Index bounds inclusive, (z, y, x).",
                              index_min_zyx=lo, index_max_zyx=hi, mm_min_xyz=vox_mm(lo), mm_max_xyz=vox_mm(hi), fill_hu=-1000),
            changed_region=dict(description=f"Voxels moved by more than {CHANGED_THRESHOLD_MM} mm by the ORGAN WARP "
                                            "(pCT frame), inside the crop box: the region 'where the change is visible' "
                                            "that a pipeline should crop to. With a rigid offset the whole volume is "
                                            "additionally misaligned by that offset.",
                                file="ground_truth/changed_region_mask.nii.gz", threshold_mm=CHANGED_THRESHOLD_MM,
                                n_voxels=int(changed.sum()), index_min_zyx=ch_lo, index_max_zyx=ch_hi,
                                mm_min_xyz=vox_mm(ch_lo), mm_max_xyz=vox_mm(ch_hi)),
            organ_mask=dict(file="ground_truth/organ_mask.nii.gz", labels={str(o["label"]): o["organ"] for o in organ_info}),
            reference_metrics=reference),
        verification=dict(
            stored_field_reproduces_sct_exactly=bool(np.array_equal(re, s_back)),
            dicom_readback_equals_generated=bool(np.array_equal(sa, s_back)),
            pct_files_in_this_folder=0),
        files=dict(preview="preview.png" if has_preview else None,
                   **{f"ground_truth/{n}": sha256_file(os.path.join(gt_dir, n)) for n in sorted(os.listdir(gt_dir))}),
    )
    with open(os.path.join(out_dir, "metadata.json"), "w") as f:
        json.dump(meta, f, indent=2)

    g = meta["ground_truth"]
    print(f"{a.scenario + '/' if a.scenario else ''}{sct_id}: done in {meta['generation']['seconds']} s")
    print(f"  organs: " + "; ".join(f"{o['organ']} {o['volume_ml']} mL, peak {o['max_mm']:g} mm, edge {o['soft_edge_mm_used']} mm"
                                    for o in organ_info))
    print(f"  warp mean {g['deformation']['organ_warp_mean_mm_in_changed_region']} mm, min Jacobian {jmin:.3f}, "
          f"rigid {'%g mm / %g deg' % (a.rigid_mm, a.rigid_deg) if rigid else 'none'}; inverse error max {inv_check[1]:.3f} mm")
    r = reference["no_registration"]["changed_region_body"], reference["perfect_inverse_warp"]["changed_region_body"]
    print(f"  MAE changed region: raw {r[0]['mae_hu'] if r[0] else '-'} HU, perfect inverse {r[1]['mae_hu'] if r[1] else '-'} HU")
    print(f"  verification: {meta['verification']}")


if __name__ == "__main__":
    main()
