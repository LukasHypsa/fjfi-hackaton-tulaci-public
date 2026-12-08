"""Modular SimpleITK pipeline for synthetic CT (sCT) quality validation.

Stages execute in order and each can be run standalone via
``uv run python -m pipeline.<stage>`` without importing unrelated stages:

    step1_io           -> Discover & load DICOM pairs as float32 SimpleITK images.
    step2_cropping     -> Detect the changed ROI and crop both volumes via SimpleITK.
    step3_registration -> Multi-resolution 3D rigid registration & resampling.
    step4_metrics      -> HU difference map, HU statistics, PSNR, and 3D SSIM.
    step5_visualize    -> Diverging HU difference heatmaps & error histograms.
    reporting          -> Cohort averages, CSV export, and terminal summary table.
    run                -> Full pipeline orchestrator (Steps 1-5) & CLI entry point.
"""
