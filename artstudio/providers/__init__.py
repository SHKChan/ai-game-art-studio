"""Provider registry. Availability is checked at runtime; nothing is substituted silently."""
from __future__ import annotations

from ..comfy.workflows import WorkflowLibrary
from ..config import APP_ROOT, Config, find_ffmpeg
from .procedural import ProceduralProvider
from .base import GenerationError, GenerationRequest, GenerationResult, JobContext, Provider, ProviderStatus
from .comfyui import ComfyUIProvider
from .others import CodexImageProvider, ExternalAssetProvider, MockGenerationProvider

# The user's own endpoints (artstudio.connections) are added by reload() as "api-…" providers. Further kinds
# (image-to-video, skeleton animation) implement the same Provider interface and are registered here.


class Registry:
    def __init__(self, cfg: Config, workspace_root, enable_mock: bool = True):
        self.cfg = cfg
        self.enable_mock = enable_mock
        self.workflows = WorkflowLibrary(APP_ROOT / "workflows" / "comfyui", workspace_root / "comfyui" / "workflows")
        self.providers: dict[str, Provider] = {}
        self.reload()

    def reload(self) -> None:
        """(Re)build the providers from the current settings. Running jobs keep the provider object they started with."""
        from .. import connections
        from .custom import build
        cfg = self.cfg
        providers: dict[str, Provider] = {
            "procedural": ProceduralProvider(),
            "comfyui": ComfyUIProvider(cfg.comfyui, self.workflows),
            "external": ExternalAssetProvider(find_ffmpeg(cfg)),
            "codex": CodexImageProvider(cfg.codex_bin, cfg.codex_timeout),
        }
        for c in connections.load(cfg):
            if c["enabled"]:
                p = build(c, connections.key_for(c), cfg.comfyui, self.workflows)
                if p is not None:
                    providers[c["id"]] = p
        if self.enable_mock:
            providers["mock"] = self.providers.get("mock") or MockGenerationProvider()
        self.providers = providers

    def get(self, pid: str) -> Provider:
        if pid not in self.providers:
            raise GenerationError(f"Unknown provider {pid}", "bad_request")
        return self.providers[pid]

    def describe(self) -> list[dict]:
        # each status may wait for a server, so ask all of them at once
        from concurrent.futures import ThreadPoolExecutor
        ps = list(self.providers.values())
        with ThreadPoolExecutor(max_workers=min(8, len(ps))) as ex:
            return list(ex.map(lambda p: p.describe(), ps))


__all__ = ["Registry", "Provider", "ProviderStatus", "GenerationRequest", "GenerationResult", "JobContext", "GenerationError"]
