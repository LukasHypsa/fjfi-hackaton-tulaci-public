# Re-score: unchanged-anatomy alignment (ground truth, 32 cases)

| Candidate | Family | Unchanged anatomy (mm) | Worst case (mm) | Changed region (mm) | Whole body (mm) | Rigid offset (mm) | RMSE (HU) | MAE (HU) | P5 MAE (HU) | Time 5 patients (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| Pure intensity (local ANTs correlation) | Intensity: Local neighborhood correlation (ANTs) | 0.263 | 0.87 | 2.207 | 0.621 | 0.222 | 132.52 | 46.75 | 48.4 | 40.5 |
| Phase 1 #34 | Hybrid: center + contour + intensity | 0.271 | 0.70 | 2.176 | 0.618 | 0.279 | 128.66 | 52.67 | 62.5 | 18.2 |
| Current champion (Mattes MI) | Intensity: Mattes mutual information | 0.290 | 0.80 | 2.217 | 0.643 | 0.287 | 130.07 | 49.29 | 48.1 | 6.3 |
| Phase 2 #48 | Hybrid: center + contour + intensity | 0.294 | 0.76 | 2.167 | 0.632 | 0.299 | 131.03 | 56.11 | 74.9 | 22.3 |
| Phase 2 #50 | Hybrid: center + contour + intensity | 0.296 | 0.78 | 2.168 | 0.633 | 0.301 | 129.52 | 55.24 | 72.2 | 22.0 |
| Center + intensity | Hybrid: center + intensity | 0.296 | 0.89 | 2.216 | 0.648 | 0.293 | 129.96 | 49.46 | 48.1 | 6.7 |
| Phase 2 #30 | Hybrid: center + contour + intensity | 0.297 | 0.75 | 2.167 | 0.634 | 0.303 | 129.60 | 55.42 | 73.0 | 22.0 |
| Phase 2 #24 | Hybrid: center + contour + intensity | 0.297 | 0.75 | 2.165 | 0.634 | 0.299 | 129.53 | 55.36 | 72.1 | 21.2 |
| Phase 2 #49 | Hybrid: center + contour + intensity | 0.299 | 0.75 | 2.165 | 0.635 | 0.306 | 131.05 | 57.02 | 77.3 | 20.5 |
| Two-stage intensity (coarse MI -> fine correlation) | Hybrid: two-stage intensity (coarse to fine) | 0.299 | 0.83 | 2.184 | 0.641 | 0.307 | 127.63 | 52.10 | 58.6 | 10.5 |
| Phase 2 #41 | Hybrid: center + contour + intensity | 0.299 | 0.75 | 2.166 | 0.635 | 0.305 | 130.17 | 55.61 | 74.3 | 20.9 |
| Phase 2 #47 | Hybrid: center + contour + intensity | 0.300 | 0.75 | 2.167 | 0.635 | 0.305 | 129.82 | 55.43 | 72.9 | 22.8 |
| Phase 2 #63 | Hybrid: center + contour + intensity | 0.300 | 0.74 | 2.168 | 0.637 | 0.306 | 129.90 | 55.52 | 72.0 | 19.4 |
| Phase 2 #46 | Hybrid: center + contour + intensity | 0.301 | 0.76 | 2.166 | 0.636 | 0.307 | 135.23 | 60.10 | 93.8 | 21.0 |
| Phase 2 #39 | Hybrid: center + contour + intensity | 0.301 | 0.76 | 2.166 | 0.637 | 0.305 | 129.86 | 55.44 | 71.9 | 21.9 |
| Phase 2 #36 | Hybrid: center + contour + intensity | 0.303 | 0.77 | 2.166 | 0.638 | 0.310 | 129.19 | 54.87 | 70.5 | 21.3 |
| Phase 1 #97 | Hybrid: two-stage intensity (coarse to fine) | 0.305 | 0.74 | 2.176 | 0.644 | 0.314 | 129.57 | 53.19 | 64.5 | 11.7 |
| Phase 2 #37 | Hybrid: center + contour + intensity | 0.305 | 0.76 | 2.168 | 0.639 | 0.310 | 129.48 | 55.42 | 70.2 | 20.8 |
| Phase 1 #99 | Hybrid: two-stage intensity (coarse to fine) | 0.307 | 0.74 | 2.177 | 0.646 | 0.316 | 129.62 | 53.65 | 64.8 | 11.8 |
| Phase 1 #95 | Hybrid: center + intensity | 0.311 | 0.87 | 2.176 | 0.648 | 0.325 | 130.60 | 56.69 | 64.6 | 12.9 |
| Phase 1 #52 | Hybrid: center + contour + intensity | 0.312 | 0.73 | 2.169 | 0.646 | 0.318 | 128.86 | 54.24 | 63.8 | 19.0 |
| Phase 1 #79 | Hybrid: contour + intensity | 0.313 | 0.70 | 2.174 | 0.647 | 0.324 | 128.59 | 53.13 | 64.0 | 22.2 |
| Phase 1 #92 | Hybrid: contour + intensity | 0.341 | 0.91 | 2.172 | 0.669 | 0.352 | 131.18 | 57.22 | 64.8 | 19.5 |
| Phase 1 #94 | Hybrid: center + intensity | 0.341 | 0.91 | 2.172 | 0.669 | 0.353 | 131.16 | 57.22 | 64.8 | 13.5 |
| Pure intensity (mean squares, clipped HU) | Intensity: Mean squares | 0.346 | 1.07 | 2.191 | 0.678 | 0.354 | 130.17 | 57.03 | 60.7 | 5.9 |
| Pure intensity (normalized cross-correlation) | Intensity: Normalized cross-correlation | 0.351 | 1.16 | 2.190 | 0.682 | 0.360 | 131.19 | 57.93 | 60.7 | 6.9 |
| Phase 1 #49 | Hybrid: center + contour | 0.619 | 4.20 | 2.472 | 0.927 | 0.762 | 133.43 | 56.35 | 46.2 | 8.0 |
| Phase 1 #61 | Contour: body outline | 0.623 | 4.25 | 2.477 | 0.931 | 0.768 | 133.62 | 56.52 | 46.1 | 7.3 |
| Phase 1 #57 | Hybrid: center + contour | 0.655 | 4.28 | 2.481 | 0.955 | 0.796 | 133.81 | 56.70 | 46.3 | 8.0 |
