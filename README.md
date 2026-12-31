# new readme
## What's new in v1.15.1
- **Drive choice before every install:** Model Finder, Setup Center "Install recommended", individual components, Ollama models, ComfyUI image/video models, face-swap models and language runtimes now ask which drive to use before anything downloads. The red HUD dialog lists fixed drives with their label, free and total space, and SSD or HDD type.
- **Recommendations and space checks:** Jiv recommends the SSD with the most free space that fits the install plus a buffer, warns when the system drive is low on space, and disables drives that are too small. Each drive suggests a folder such as `D:\JivAI`, which you can change with the folder picker. A confirmation then shows the total download size.
- **Remember my choice:** optionally save the drive and folder. Jiv still asks before every install, with the saved choice pre-selected for one-click confirmation. Settings → Install drive resets the saved choice.
- **Ollama:** Jiv starts or restarts the Ollama server it manages with `OLLAMA_MODELS` set to the chosen folder. If Ollama is managed outside Jiv, the dialog explains how to change its location. Existing models stay where they are unless you choose and confirm moving them.
- **Chat:** asking Jiv to install a model in chat replies with a drive-choice card. Nothing downloads until you choose a drive and confirm.
- **Setup Center:** "Install recommended" and individual Ollama components now install Ollama and download the selected Ollama models to the chosen drive. Previously installed ComfyUI models remain available through ComfyUI's extra model paths.

## What's new in v1.15.0
- **Model Finder (Setup Center):** finds uncensored / abliterated chat models on the Ollama library and Hugging Face (GGUF, installed with `ollama pull`, including `hf.co/...`), and NSFW image/video checkpoints on Hugging Face and Civitai when Adult Studio's 18+ opt-in is on. Shows size, fit, installed/missing, licence, source, downloads and updated date; **Find missing** lists what fits and isn't installed. Nothing downloads until you confirm with **Approve and Install**. Minor-related and face-swap/nudify models are excluded; NSFW checkpoints always bring the required local safety check.
- **Packaging:** update packages no longer bundle `screenshots/` or other non-app folders.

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
