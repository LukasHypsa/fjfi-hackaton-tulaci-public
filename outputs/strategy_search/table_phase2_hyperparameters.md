# Phase 2: hyperparameter polish of the winning architecture (best trial per range)

| Parameter | Option | Selected | Trials | Passed gate | Best GT error (mm) | Median GT error (mm) | Above rigid limit (mm) | Worst case (mm) | Rigid offset error (mm) | RMSE (HU) | MAE (HU) | SSIM | Known shift (mm) | Time 5 patients (s) | Time per GT case (s) | Best trial |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Polished architecture (optimizer + sampling)** | **L-BFGS-B + Random subset** | **✓** | **46** | **46** | **2.165** | **2.170** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Polished architecture (optimizer + sampling) | L-BFGS-B + All voxels |  | 6 | 6 | 2.169 | 2.179 | 0.133 | 3.066 | 0.318 | 130.2 | 55.8 | 0.867 | 0.099 | 29.9 | 5.1 | P2 #38 |
| Polished architecture (optimizer + sampling) | Line-search conjugate gradient + All voxels |  | 9 | 9 | 2.175 | 2.182 | 0.138 | 3.063 | 0.310 | 129.9 | 53.6 | 0.872 | 0.070 | 23.5 | 3.7 | P2 #20 |
| Polished architecture (optimizer + sampling) | Line-search conjugate gradient + Random subset |  | 6 | 6 | 2.176 | 2.180 | 0.139 | 3.066 | 0.279 | 128.7 | 52.7 | 0.873 | 0.106 | 32.1 | 5.2 | P2 #1 |
| Mattes MI histogram bins | 12–23 bins |  | 5 | 5 | 2.187 | 2.189 | 0.150 | 3.104 | 0.368 | 131.6 | 58.4 | 0.856 | 0.050 | 21.4 | 3.7 | P2 #18 |
| Mattes MI histogram bins | 24–35 bins |  | 4 | 4 | 2.175 | 2.179 | 0.139 | 3.011 | 0.363 | 130.1 | 55.3 | 0.869 | 0.099 | 21.3 | 3.9 | P2 #8 |
| Mattes MI histogram bins | 36–47 bins |  | 9 | 9 | 2.171 | 2.184 | 0.135 | 3.115 | 0.331 | 129.0 | 54.7 | 0.869 | 0.078 | 38.6 | 8.3 | P2 #28 |
| **Mattes MI histogram bins** | **48–55 bins** | **✓** | **13** | **13** | **2.165** | **2.176** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Mattes MI histogram bins | 56–64 bins |  | 36 | 36 | 2.165 | 2.170 | 0.129 | 2.999 | 0.306 | 131.0 | 57.0 | 0.863 | 0.090 | 24.9 | 4.3 | P2 #49 |
| Iterations per resolution level | 10–19 iterations |  | 14 | 14 | 2.167 | 2.177 | 0.130 | 3.050 | 0.305 | 129.8 | 55.4 | 0.868 | 0.092 | 29.9 | 4.8 | P2 #47 |
| Iterations per resolution level | 20–29 iterations |  | 13 | 13 | 2.166 | 2.176 | 0.129 | 3.055 | 0.307 | 135.2 | 60.1 | 0.855 | 0.087 | 23.7 | 4.4 | P2 #46 |
| Iterations per resolution level | 30–39 iterations |  | 16 | 16 | 2.166 | 2.179 | 0.130 | 3.086 | 0.310 | 129.2 | 54.9 | 0.869 | 0.096 | 34.0 | 5.9 | P2 #36 |
| Iterations per resolution level | 40–49 iterations |  | 10 | 10 | 2.165 | 2.169 | 0.128 | 3.070 | 0.305 | 130.2 | 55.6 | 0.867 | 0.097 | 24.8 | 4.5 | P2 #41 |
| **Iterations per resolution level** | **50–60 iterations** | **✓** | **14** | **14** | **2.165** | **2.170** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Coarse-level blur (Gaussian sigma) | 0 mm blur |  | 5 | 5 | 2.169 | 2.176 | 0.132 | 3.056 | 0.318 | 128.9 | 54.2 | 0.871 | 0.081 | 22.6 | 4.0 | P2 #0 |
| Coarse-level blur (Gaussian sigma) | 0.25 mm blur |  | 3 | 3 | 2.176 | 2.179 | 0.139 | 3.168 | 0.323 | 129.6 | 55.1 | 0.869 | 0.056 | 23.2 | 3.9 | P2 #29 |
| Coarse-level blur (Gaussian sigma) | 0.5 mm blur |  | 5 | 5 | 2.169 | 2.186 | 0.133 | 3.066 | 0.318 | 130.2 | 55.8 | 0.867 | 0.099 | 29.9 | 5.1 | P2 #38 |
| Coarse-level blur (Gaussian sigma) | 0.75 mm blur |  | 8 | 8 | 2.166 | 2.180 | 0.129 | 3.059 | 0.304 | 129.9 | 55.4 | 0.868 | 0.090 | 26.5 | 5.2 | P2 #39 |
| Coarse-level blur (Gaussian sigma) | 1 mm blur |  | 3 | 3 | 2.167 | 2.174 | 0.130 | 3.074 | 0.300 | 129.9 | 55.5 | 0.868 | 0.087 | 24.1 | 4.5 | P2 #63 |
| Coarse-level blur (Gaussian sigma) | 1.25 mm blur |  | 4 | 4 | 2.169 | 2.176 | 0.132 | 3.091 | 0.311 | 130.0 | 55.7 | 0.867 | 0.076 | 25.9 | 5.2 | P2 #31 |
| Coarse-level blur (Gaussian sigma) | 1.5 mm blur |  | 2 | 2 | 2.166 | 2.171 | 0.130 | 3.086 | 0.310 | 129.2 | 54.9 | 0.869 | 0.096 | 34.0 | 5.9 | P2 #36 |
| Coarse-level blur (Gaussian sigma) | 1.75 mm blur |  | 5 | 5 | 2.167 | 2.171 | 0.130 | 3.050 | 0.305 | 129.8 | 55.4 | 0.868 | 0.092 | 29.9 | 4.8 | P2 #47 |
| Coarse-level blur (Gaussian sigma) | 2 mm blur |  | 2 | 2 | 2.168 | 2.175 | 0.131 | 3.062 | 0.301 | 129.5 | 55.2 | 0.869 | 0.111 | 29.5 | 5.0 | P2 #50 |
| **Coarse-level blur (Gaussian sigma)** | **2.25 mm blur** | **✓** | **12** | **12** | **2.165** | **2.173** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Coarse-level blur (Gaussian sigma) | 2.5 mm blur |  | 6 | 6 | 2.165 | 2.174 | 0.128 | 3.070 | 0.305 | 130.2 | 55.6 | 0.867 | 0.097 | 24.8 | 4.5 | P2 #41 |
| Coarse-level blur (Gaussian sigma) | 2.75 mm blur |  | 5 | 5 | 2.171 | 2.175 | 0.134 | 3.064 | 0.320 | 129.5 | 54.9 | 0.869 | 0.077 | 24.6 | 4.9 | P2 #21 |
| Coarse-level blur (Gaussian sigma) | 3 mm blur |  | 7 | 7 | 2.165 | 2.170 | 0.129 | 2.999 | 0.306 | 131.0 | 57.0 | 0.863 | 0.090 | 24.9 | 4.3 | P2 #49 |
| Intensity mask threshold (HU) | −950 to −801 HU mask |  | 3 | 3 | 2.187 | 2.200 | 0.150 | 3.051 | 0.285 | 127.8 | 51.0 | 0.878 | 0.031 | 21.0 | 3.2 | P2 #7 |
| Intensity mask threshold (HU) | −800 to −651 HU mask |  | 6 | 6 | 2.176 | 2.193 | 0.139 | 3.168 | 0.323 | 129.6 | 55.1 | 0.869 | 0.056 | 23.2 | 3.9 | P2 #29 |
| Intensity mask threshold (HU) | −650 to −501 HU mask |  | 14 | 14 | 2.169 | 2.184 | 0.132 | 3.051 | 0.319 | 129.7 | 55.1 | 0.869 | 0.079 | 21.0 | 3.9 | P2 #22 |
| Intensity mask threshold (HU) | −500 to −351 HU mask |  | 28 | 28 | 2.166 | 2.175 | 0.129 | 3.059 | 0.304 | 129.9 | 55.4 | 0.868 | 0.090 | 26.5 | 5.2 | P2 #39 |
| **Intensity mask threshold (HU)** | **−350 to −300 HU mask** | **✓** | **16** | **16** | **2.165** | **2.169** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Random samples per evaluation | 20k–60k samples |  | 7 | 7 | 2.169 | 2.179 | 0.132 | 3.051 | 0.319 | 129.7 | 55.1 | 0.869 | 0.079 | 21.0 | 3.9 | P2 #22 |
| Random samples per evaluation | 60k–90k samples |  | 16 | 16 | 2.165 | 2.171 | 0.129 | 2.999 | 0.306 | 131.0 | 57.0 | 0.863 | 0.090 | 24.9 | 4.3 | P2 #49 |
| **Random samples per evaluation** | **90k–120k samples** | **✓** | **18** | **18** | **2.165** | **2.170** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Random samples per evaluation | 120k–200k samples |  | 11 | 11 | 2.166 | 2.171 | 0.129 | 3.059 | 0.304 | 129.9 | 55.4 | 0.868 | 0.090 | 26.5 | 5.2 | P2 #39 |
| **L-BFGS-B gradient tolerance** | **1e-6–3e-6 tolerance** | **✓** | **24** | **24** | **2.165** | **2.170** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| L-BFGS-B gradient tolerance | 3e-6–1e-5 tolerance |  | 13 | 13 | 2.167 | 2.174 | 0.130 | 3.039 | 0.299 | 131.0 | 56.1 | 0.866 | 0.093 | 28.8 | 4.5 | P2 #48 |
| L-BFGS-B gradient tolerance | 1e-5–3e-5 tolerance |  | 7 | 7 | 2.167 | 2.169 | 0.130 | 3.050 | 0.303 | 129.6 | 55.4 | 0.868 | 0.094 | 29.2 | 4.7 | P2 #30 |
| L-BFGS-B gradient tolerance | 3e-5–1e-4 tolerance |  | 8 | 8 | 2.169 | 2.184 | 0.133 | 3.066 | 0.318 | 130.2 | 55.8 | 0.867 | 0.099 | 29.9 | 5.1 | P2 #38 |
| **Interpolation during registration** | **Linear** | **✓** | **58** | **58** | **2.165** | **2.175** | **0.128** | **3.049** | **0.299** | **129.5** | **55.4** | **0.868** | **0.083** | **28.1** | **4.7** | **P2 #24** |
| Interpolation during registration | B-spline |  | 9 | 9 | 2.171 | 2.189 | 0.135 | 3.115 | 0.331 | 129.0 | 54.7 | 0.869 | 0.078 | 38.6 | 8.3 | P2 #28 |
