# Phase 1: every tested registration mode (best gate-passing trial per option)

| Parameter | Option | Selected | Trials | Passed gate | Best GT error (mm) | Median GT error (mm) | Above rigid limit (mm) | Worst case (mm) | Rigid offset error (mm) | RMSE (HU) | MAE (HU) | SSIM | Known shift (mm) | Time 5 patients (s) | Time per GT case (s) | Best trial |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Registration strategy (stage combination)** | **Hybrid: center + contour + intensity** | **✓** | **36** | **20** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Registration strategy (stage combination) | Hybrid: contour + intensity |  | 29 | 23 | 2.172 | 2.179 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Registration strategy (stage combination) | Hybrid: center + intensity |  | 10 | 8 | 2.172 | 2.194 | 0.136 | 3.020 | 0.353 | 131.2 | 57.2 | 0.859 | 0.099 | 14.3 | 2.3 | P1 #94 |
| Registration strategy (stage combination) | Hybrid: two- stage intensity (coarse to fine) |  | 4 | 4 | 2.176 | 2.178 | 0.139 | 3.034 | 0.314 | 129.6 | 53.2 | 0.874 | 0.113 | 11.1 | 2.0 | P1 #97 |
| Registration strategy (stage combination) | Intensity: Normalized cross- correlation |  | 1 | 1 | 2.190 | 2.190 | 0.153 | 3.062 | 0.360 | 131.2 | 57.9 | 0.858 | 0.038 | 5.6 | 0.9 | P1 #6 |
| Registration strategy (stage combination) | Intensity: Mean squares |  | 1 | 1 | 2.191 | 2.191 | 0.155 | 3.085 | 0.354 | 130.2 | 57.0 | 0.861 | 0.024 | 5.0 | 0.8 | P1 #7 |
| Registration strategy (stage combination) | Intensity: Local neighborhood correlation (ANTs) |  | 1 | 1 | 2.207 | 2.207 | 0.170 | 3.128 | 0.222 | 132.5 | 46.8 | 0.882 | 0.392 | 38.2 | 7.1 | P1 #9 |
| Registration strategy (stage combination) | Intensity: Mattes mutual information |  | 1 | 1 | 2.217 | 2.217 | 0.181 | 3.198 | 0.287 | 130.1 | 49.3 | 0.877 | 0.251 | 5.4 | 0.8 | P1 #5 |
| Registration strategy (stage combination) | Hybrid: center + contour |  | 13 | 3 | 2.472 | 2.481 | 0.436 | 9.319 | 0.762 | 133.4 | 56.4 | 0.854 | 0.219 | 8.0 | 1.4 | P1 #49 |
| Registration strategy (stage combination) | Contour: body outline |  | 2 | 1 | 2.477 | 2.477 | 0.440 | 9.432 | 0.768 | 133.6 | 56.5 | 0.854 | 0.219 | 6.6 | 1.2 | P1 #61 |
| Registration strategy (stage combination) | Unregistered (no alignment) |  | 2 | 0 | – | – | – | – | – | – | – | – | – | – | – |  |
| Registration strategy (stage combination) | Center of image: geometric center |  | 1 | 0 | – | – | – | – | – | – | – | – | – | – | – |  |
| Registration strategy (stage combination) | Center of image: center of mass |  | 3 | 0 | – | – | – | – | – | – | – | – | – | – | – |  |
| Registration strategy (stage combination) | Intensity: Joint- histogram mutual information |  | 1 | 0 | – | – | – | – | – | – | – | – | – | – | – |  |
| Registration strategy (stage combination) | Contour: bone surface |  | 2 | 0 | – | – | – | – | – | – | – | – | – | – | – |  |
| **Stage 1: initial alignment** | **Bone center of mass** | **✓** | **26** | **16** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 1: initial alignment | None |  | 44 | 32 | 2.172 | 2.181 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Stage 1: initial alignment | Body center of mass |  | 18 | 8 | 2.176 | 2.208 | 0.140 | 3.079 | 0.296 | 130.0 | 52.9 | 0.872 | 0.087 | 78.4 | 15.5 | P1 #44 |
| Stage 1: initial alignment | Geometric center |  | 8 | 4 | 2.179 | 2.193 | 0.142 | 3.130 | 0.329 | 128.7 | 54.4 | 0.870 | 0.073 | 27.9 | 4.3 | P1 #59 |
| Stage 1: initial alignment | Lung+body center of mass |  | 11 | 3 | 2.179 | 2.494 | 0.142 | 3.038 | 0.350 | 129.5 | 54.5 | 0.866 | 0.057 | 21.8 | 3.5 | P1 #58 |
| **Stage 2: contour alignment** | **Bone surface (distance map)** | **✓** | **55** | **35** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 2: contour alignment | None |  | 25 | 16 | 2.172 | 2.188 | 0.136 | 3.020 | 0.353 | 131.2 | 57.2 | 0.859 | 0.099 | 14.3 | 2.3 | P1 #94 |
| Stage 2: contour alignment | Body outline (smoothed mask) |  | 14 | 11 | 2.176 | 2.208 | 0.139 | 3.030 | 0.330 | 130.7 | 54.8 | 0.867 | 0.043 | 22.1 | 3.7 | P1 #81 |
| Stage 2: contour alignment | Body outline (distance map) |  | 13 | 1 | 4.069 | 4.069 | 2.032 | 32.256 | 2.341 | 142.1 | 62.3 | 0.843 | 0.217 | 36.0 | 5.0 | P1 #106 |
| **Stage 3: similarity metric** | **Mattes mutual information** | **✓** | **54** | **43** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: similarity metric | Local correlation (ANTs) |  | 10 | 2 | 2.176 | 2.192 | 0.140 | 3.079 | 0.296 | 130.0 | 52.9 | 0.872 | 0.087 | 78.4 | 15.5 | P1 #44 |
| Stage 3: similarity metric | Normalized cross-correlation |  | 9 | 7 | 2.182 | 2.204 | 0.145 | 3.079 | 0.319 | 129.2 | 56.6 | 0.864 | 0.105 | 32.8 | 6.1 | P1 #82 |
| Stage 3: similarity metric | Joint-histogram mutual information |  | 7 | 3 | 2.185 | 2.200 | 0.148 | 3.125 | 0.325 | 246.3 | 165.6 | 0.716 | 0.071 | 20.9 | 3.5 | P1 #24 |
| Stage 3: similarity metric | Mean squares |  | 4 | 4 | 2.186 | 2.196 | 0.149 | 3.022 | 0.372 | 131.4 | 58.7 | 0.856 | 0.133 | 16.2 | 2.5 | P1 #26 |
| **Stage 3: optimization algorithm** | **L-BFGS-B** | **✓** | **6** | **5** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: optimization algorithm | Line-search conjugate gradient |  | 41 | 31 | 2.172 | 2.178 | 0.135 | 3.019 | 0.292 | 128.9 | 53.6 | 0.872 | 0.119 | 17.3 | 2.7 | P1 #34 |
| Stage 3: optimization algorithm | Fixed-step gradient descent |  | 11 | 9 | 2.172 | 2.176 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Stage 3: optimization algorithm | Line-search gradient descent |  | 19 | 11 | 2.176 | 2.201 | 0.140 | 3.079 | 0.296 | 130.0 | 52.9 | 0.872 | 0.087 | 78.4 | 15.5 | P1 #44 |
| Stage 3: optimization algorithm | (1+1) evolutionary |  | 4 | 1 | 2.189 | 2.189 | 0.152 | 3.055 | 0.339 | 130.1 | 54.5 | 0.870 | 0.106 | 50.1 | 8.2 | P1 #30 |
| Stage 3: optimization algorithm | Powell |  | 3 | 2 | 2.194 | 3.305 | 0.157 | 3.081 | 0.231 | 128.6 | 50.6 | 0.879 | 0.045 | 55.8 | 9.0 | P1 #83 |
| **Stage 3: multi-resolution pyramid & blur** | **2-scale (no blur)** | **✓** | **29** | **20** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: multi-resolution pyramid & blur | 2-scale (1.5 mm blur) |  | 35 | 28 | 2.172 | 2.181 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Stage 3: multi-resolution pyramid & blur | 2-scale (2 mm blur) |  | 2 | 2 | 2.179 | 2.182 | 0.142 | 3.028 | 0.295 | 128.7 | 52.3 | 0.875 | 0.093 | 13.9 | 2.3 | P1 #96 |
| Stage 3: multi-resolution pyramid & blur | 3-scale (2 mm blur) |  | 2 | 1 | 2.179 | 2.179 | 0.142 | 3.055 | 0.336 | 129.2 | 54.5 | 0.870 | 0.088 | 27.9 | 5.2 | P1 #66 |
| Stage 3: multi-resolution pyramid & blur | 1-scale (no blur) |  | 7 | 4 | 2.179 | 2.191 | 0.143 | 3.029 | 0.273 | 128.9 | 52.9 | 0.873 | 0.047 | 15.2 | 2.5 | P1 #28 |
| Stage 3: multi-resolution pyramid & blur | 2-scale (1 mm blur) |  | 4 | 1 | 2.187 | 2.187 | 0.150 | 3.032 | 0.406 | 133.7 | 61.5 | 0.847 | 0.116 | 11.8 | 1.5 | P1 #104 |
| Stage 3: multi-resolution pyramid & blur | 3-scale (3 mm blur) |  | 5 | 3 | 2.189 | 2.208 | 0.152 | 3.055 | 0.339 | 130.1 | 54.5 | 0.870 | 0.106 | 50.1 | 8.2 | P1 #30 |
| **Stage 3: intensity mask (which voxels count)** | **> -500 HU** | **✓** | **55** | **41** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: intensity mask (which voxels count) | > -950 HU |  | 17 | 11 | 2.179 | 2.201 | 0.142 | 3.038 | 0.350 | 129.5 | 54.5 | 0.866 | 0.057 | 21.8 | 3.5 | P1 #58 |
| Stage 3: intensity mask (which voxels count) | Whole ROI (no mask) |  | 5 | 3 | 2.189 | 2.208 | 0.152 | 3.039 | 0.363 | 129.3 | 54.2 | 0.870 | 0.034 | 36.4 | 6.0 | P1 #93 |
| Stage 3: intensity mask (which voxels count) | > 200 HU |  | 7 | 4 | 2.200 | 3.136 | 0.164 | 3.207 | 0.284 | 135.3 | 57.7 | 0.859 | 0.080 | 9.8 | 1.5 | P1 #56 |
| **Stage 3: voxel sampling strategy** | **Random subset** | **✓** | **31** | **22** | **2.169** | **2.188** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: voxel sampling strategy | All voxels |  | 42 | 26 | 2.172 | 2.178 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Stage 3: voxel sampling strategy | Regular grid subset |  | 11 | 11 | 2.173 | 2.179 | 0.137 | 3.036 | 0.347 | 130.3 | 54.8 | 0.869 | 0.102 | 20.6 | 6.4 | P1 #102 |
| Stage 3: mutual-information histogram bins | 16 |  | 3 | 3 | 2.179 | 2.201 | 0.142 | 3.130 | 0.329 | 128.7 | 54.4 | 0.870 | 0.073 | 27.9 | 4.3 | P1 #59 |
| Stage 3: mutual-information histogram bins | 20 |  | 3 | 1 | 2.179 | 2.179 | 0.142 | 3.063 | 0.320 | 128.8 | 53.2 | 0.874 | 0.122 | 13.1 | 1.9 | P1 #100 |
| Stage 3: mutual-information histogram bins | 24 |  | 6 | 4 | 2.177 | 2.200 | 0.140 | 3.035 | 0.316 | 129.6 | 53.6 | 0.872 | 0.125 | 12.3 | 2.0 | P1 #99 |
| Stage 3: mutual-information histogram bins | 32 |  | 29 | 25 | 2.172 | 2.176 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| Stage 3: mutual-information histogram bins | 48 |  | 7 | 5 | 2.172 | 2.178 | 0.135 | 3.019 | 0.292 | 128.9 | 53.6 | 0.872 | 0.119 | 17.3 | 2.7 | P1 #34 |
| **Stage 3: mutual-information histogram bins** | **64** | **✓** | **6** | **5** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| **Stage 3: HU preprocessing** | **Raw HU** | **✓** | **81** | **56** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: HU preprocessing | Clipped (-1000..1500) |  | 2 | 2 | 2.186 | 2.189 | 0.149 | 3.022 | 0.372 | 131.4 | 58.7 | 0.856 | 0.133 | 16.2 | 2.5 | P1 #26 |
| Stage 3: HU preprocessing | Clipped (soft tissue) |  | 1 | 1 | 2.200 | 2.200 | 0.164 | 3.207 | 0.284 | 135.3 | 57.7 | 0.859 | 0.080 | 9.8 | 1.5 | P1 #56 |
| **Stage 3: interpolation during registration** | **Linear** | **✓** | **57** | **38** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: interpolation during registration | B-spline |  | 27 | 21 | 2.174 | 2.179 | 0.137 | 3.049 | 0.324 | 128.6 | 53.1 | 0.873 | 0.112 | 24.3 | 3.6 | P1 #79 |
| **Stage 3: rotation/translation scaling** | **Jacobian estimate** | **✓** | **14** | **11** | **2.169** | **2.179** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 3: rotation/translation scaling | Physical-shift estimate |  | 70 | 48 | 2.172 | 2.183 | 0.136 | 3.020 | 0.352 | 131.2 | 57.2 | 0.859 | 0.099 | 19.9 | 3.0 | P1 #92 |
| **Stage 4: final full-resolution polish** | **Cross-correlation polish** | **✓** | **49** | **39** | **2.169** | **2.178** | **0.132** | **3.056** | **0.318** | **128.9** | **54.2** | **0.871** | **0.081** | **23.1** | **3.9** | **P1 #52** |
| Stage 4: final full-resolution polish | Mean-squares polish (clipped HU) |  | 13 | 10 | 2.174 | 2.181 | 0.137 | 3.049 | 0.324 | 128.6 | 53.1 | 0.873 | 0.112 | 24.3 | 3.6 | P1 #79 |
| Stage 4: final full-resolution polish | None |  | 16 | 9 | 2.190 | 2.208 | 0.153 | 3.062 | 0.360 | 131.2 | 57.9 | 0.858 | 0.038 | 5.6 | 0.9 | P1 #6 |
| Stage 4: final full-resolution polish | Dense Mattes MI polish |  | 6 | 1 | 2.200 | 2.200 | 0.163 | 3.112 | 0.346 | 132.4 | 52.1 | 0.867 | 0.221 | 19.5 | 3.0 | P1 #29 |
