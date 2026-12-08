# HackFJFI 2026 Task 3

**Validating Synthetic CT Quality**

## Background

In radiotherapy, a **planning CT (pCT)** is the standard image used to plan a patient's treatment, since its Hounsfield Unit (HU) values are needed to calculate radiation dose. Recent AI methods can generate a **synthetic CT (sCT)** from other imaging, such as MRI, which could reduce the need for an extra CT scan. Before an sCT can be trusted, we have to check how closely it matches the real CT. **Your challenge is to build a Python tool that does this check automatically.**

## Objective

Write a Python script that takes pairs of pCT and sCT images, focus on the region where the change is visible (disregard the unchanged areas – crop trem), and evaluates how similar they are, both **qualitatively** (visually) and **quantitatively** (with numbers).

## Input

You will be given **5 patient cases (image pairs)**. Each case consists of:

- one pCT (the reference image)
- one sCT (the generated image to be evaluated)

The two images of a pair will not necessarily be perfectly aligned.

## Tasks

### Rigid Image Registration (RIR)

Align the sCT to the pCT using rigid registration (translation and rotation only, no deformation). Do the registration only for the region where the change is clearly visible and crop the rest, since we want to treat the shifted region, the match there is most important (the sCT images are already cropped, but crop them even more, do the same for the pCT). This ensures that any differences measured afterwards reflect image quality rather than patient positioning.

You are free to choose your registration strategy, for example:

- **Intensity-based** (optimising a similarity metric such as mutual information or mean squares)
- **Center-of-image-based** (aligning the geometric centres or centres of mass of the images)
- **Contour-based** (aligning the body outline or other structures)

Choose the approach you consider most appropriate and be ready to justify it. You may also combine strategies (e.g. a centre-based initialisation followed by an intensity-based refinement). The approach you choose is part of the evaluation.

### Qualitative Validation: HU Difference Map

Once the images are registered, subtract them voxel by voxel to produce an **HU difference image**:

> *HU_difference = sCT − pCT*

Visualise this map (for example, with a diverging colormap centred on zero) alongside the pCT and sCT, so a viewer can see where the sCT deviates and by how much.

### Quantitative Validation

Compute the following for each patient:

- **HU statistics** of the difference image, such as Mean Absolute Error (MAE), Mean Error (bias), standard deviation, and optionally the full distribution (histogram).
- **PSNR** (Peak Signal-to-Noise Ratio)
- **SSIM** (Structural Similarity Index)

Think carefully about the details: which region should be evaluated (the whole image or only the patient body, excluding the background air?), and which intensity range should be used for PSNR and SSIM? Justify your choices in your report.

### Clear Result Reporting

Your script should print an understandable summary of the validation results for each sCT in the terminal (for example, the metrics per patient and an overall verdict on how well the sCT matches the pCT). A user who is not familiar with your code should be able to run it, read the output, and understand the quality of each sCT immediately.

## Recommended Tools

We recommend using the open-source software **3D Slicer** ([https://www.slicer.org](https://www.slicer.org)) to explore and visualise your data. It is useful for:

- Inspecting the images and understanding the data before coding
- Visually checking your registration results
- Comparing your script's outputs (e.g. the difference map) with what you see in Slicer

Python libraries that may be helpful: NumPy, SimpleITK (or ITK-Elastix), scikit-image, Matplotlib, Pandas, and nibabel or pydicom depending on the image format.

## Deliverables

1. **A well-documented Python script** that runs end-to-end on all patient pairs with a single command.
2. **Qualitative output:** figures showing the pCT, registered sCT, and HU difference map for each patient.
3. **Quantitative output:** a summary table (CSV or similar) with the HU statistics, PSNR, and SSIM for every patient, plus an average across patients.
4. **A short write-up (1-2 pages)** explaining your methodology and design choices, interpreting your results (Which patient is best? Where are the largest errors? Do the metrics agree with what you see visually?), and discussing the limitations of your approach.

## Evaluation Criteria

The winning solution will be chosen based on the following criteria:

| Criterion | What we look for |
| :-- | :-- |
| **Correctness** | Registration, subtraction and metrics are implemented properly |
| **Optimization** | The script is efficient and makes good use of resources (vectorised operations, no unnecessary computation, sensible memory usage) |
| **Speed** | The script has a short total runtime on all patient pairs (execution time will be measured on the same machine for all teams) |
| **Registration approach** | The choice and implementation of the registration method (intensity-based, center-of-image-based, contour-based, or a combination) and how well it is justified |
| **User-friendliness** | The script is easy to run, and its printed output clearly communicates the validation results of each sCT |
| **Code quality** | Readable, well-structured, commented, reproducible |
| **Visualisation** | Clear and informative figures |
| **Interpretation & critical thinking** | Sensible discussion of the results and their clinical meaning, justified choices (masking, intensity range), and awareness of limitations |

*Note: speed and optimization should not come at the expense of correctness. A fast script with poor registration or incorrect metrics will be penalised.*

## Bonus Ideas (optional)

- Include extra metrics beyond the proposed ones for the validation.
- Compare HU errors across tissue types (air, soft tissue, bone).
- Evaluate how sensitive the metrics are to registration quality.
- Automatically generate a summary report (PDF or HTML).

## Final Note

There is no single "correct" answer. A good solution is technically sound, fast, easy to use, clearly explained, and shows that you understand *why* each step matters for clinical use.

**Good luck, and have fun!**
