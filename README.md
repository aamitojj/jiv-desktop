# new readme
## What's new in v1.14.0
- **Full Security Audit & Code Quality Improvements:** Fixed runtime bugs in `/api/media/gpu-mode`, `http_post`, and `ComfyUI-MultiGPU` installation; removed `shell=True` command injection risks in `open_target` and `selfupdate`; added zip-slip checks, XML DOCTYPE/ENTITY rejection, Unicode homoglyph and zero-width hardening across adult/media/face-swap filters, expanded secret masking (`colibri_key`, `civitai_token`), closed unclosed `ZipFile` handles, added job-history memory pruning, and improved modal/chat ARIA and Escape-key accessibility.

## What's new in v1.13.0
- **Local Face Swap (Photo & Video):** On-demand Setup Center install for GHOST 256 (Apache-2.0) + OpenCV YuNet (MIT) + ArcFace + optional GFPGAN v1.4 enhancer on ONNX Runtime (DirectML/CUDA/CPU). Includes photo upload, "Use my face" webcam capture, preview, video frame-range trim with audio preservation, progress/ETA, and strict non-sexual/adult-only safeguards with permanent "AI-edited" watermark and EXIF/XMP/MP4 metadata. Unavailable in Adult Studio.

## What's new in v1.12.1
- **Required local safety classifier:** Adult Studio automatically installs offline NSFW and age-estimation models. Adult-mode generation and normal-mode image input are blocked if the classifier is missing or broken. Videos are checked across sampled frames, and flagged output is discarded and logged.

## What's new in v1.12.0
- **Automated Setup Center:** Hardware-aware 6-tier local AI installer (Ollama, ComfyUI portable, open image & video models) with drive picker, resumable SHA-256 downloads, disk-space checks, and per-component uninstall.
- **Images & Video Tab (Multi-GPU):** Local text-to-image, variations, 4× upscaling, text-to-video, and image-to-video via ComfyUI with Single / Offload (`ComfyUI-MultiGPU`) / Parallel (2-instance) GPU modes and built-in GPU benchmark.
- **Strict Safety Hard Limits:** Code-enforced blocks on minors/youthful framing, real/identifiable people, non-consent, and input images in 18+ Adult Studio; full audit logging.
