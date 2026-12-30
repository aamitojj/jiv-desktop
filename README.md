# new readme
## What's new in v1.12.1
- **Required local safety classifier:** Adult Studio automatically installs offline NSFW and age-estimation models. Adult-mode generation and normal-mode image input are blocked if the classifier is missing or broken. Videos are checked across sampled frames, and flagged output is discarded and logged.

## What's new in v1.12.0
- **Automated Setup Center:** Hardware-aware 6-tier local AI installer (Ollama, ComfyUI portable, open image & video models) with drive picker, resumable SHA-256 downloads, disk-space checks, and per-component uninstall.
- **Images & Video Tab (Multi-GPU):** Local text-to-image, variations, 4× upscaling, text-to-video, and image-to-video via ComfyUI with Single / Offload (`ComfyUI-MultiGPU`) / Parallel (2-instance) GPU modes and built-in GPU benchmark.
- **Strict Safety Hard Limits:** Code-enforced blocks on minors/youthful framing, real/identifiable people, non-consent, and input images in 18+ Adult Studio; full audit logging.
