"""TraceLens: Multimodal Visual Incident & Architecture Forensic Debugger.

Powered directly by Nebius Token Factory (https://api.tokenfactory.nebius.com/v1/chat/completions)
and NVIDIA Nemotron 3.5 Super VL (nvidia/Nemotron-3.5-Super-VL).
"""

__version__ = "1.0.0"
NEBIUS_API_BASE = "https://api.tokenfactory.nebius.com/v1"
NEBIUS_CHAT_ENDPOINT = f"{NEBIUS_API_BASE}/chat/completions"
DEFAULT_MODEL = "nvidia/Nemotron-3.5-Super-VL"
