"""An example community scanner for Unstuffy: ComfyUI model folders.

Put this file in a folder you list under "scanners" in ~/.config/unstuffy/config.json.
A scanner only finds and describes. It returns paths; Unstuffy measures them, shows them
in the workspace named below, and owns every action (Analyse, Merge, Archive, Remove,
Protect), each with a preview and a confirm. A scanner never changes files.
"""
import os

NAME = "ComfyUI"
WORKSPACE = "ai"                      # ai, creator, developer or general
CATEGORY = "ComfyUI models"           # the group its rows appear under


def scan(ctx):
    root = ctx.H("ComfyUI", "models")
    out = []
    for kind in ctx.listdirs(root):   # checkpoints, loras, vae, ...
        out.append({
            "name": f"ComfyUI {kind.name}",
            "path": kind.path,
            "use": "ComfyUI",                       # leave out when you can't tell: shown as unknown use
            "get_back": "Download again from the model sites",
            "notes": ["ComfyUI loads these by folder name"],
        })
    return out
