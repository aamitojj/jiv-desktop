"""Create an explicit, confirmed drive choice for tests of existing install routes."""
from jiv import drives as DR, ollama_location as OL


def token(endpoint, request, folder, *, state="confirmed", ids=None, media=None, ollama=None):
    endpoint = DR.clean_endpoint(endpoint)
    drives = DR.fixed_drives()
    d = DR.drive_for(folder, drives)
    if d is None:
        raise AssertionError(f"test folder {folder} is not on a fixed drive")
    if media is None:
        media = endpoint in ("/api/setup/center/install", "/api/setup/center/safety", "/api/setup/center/faceswap")
    if ollama is None:
        ollama = endpoint in ("/api/ollama/pull", "/api/ollama/install")
    info = {"items": [], "total_gb": 0.1, "disk_gb": 0.1, "media": media, "ollama": ollama,
            "ids": list(ids or []), "unknown_size": False, "note": ""}
    t = DR.create_session(endpoint, request, info)
    DR.TOKENS[t].update(state=state, drive=d["path"], folder=str(folder),
                        ollama_dir=OL.target(folder) if ollama else "", move=False, move_gb=0.0)
    return t
