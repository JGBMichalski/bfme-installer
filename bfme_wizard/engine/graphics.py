"""The graphics backend's name, and which one suits this computer."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


class Graphics:
    """The graphics backends: their names, and which one suits this computer."""

    PROBE_TIMEOUT_SEC = 20  # a hung driver must not stop the setup
    PACKAGE_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds bfme_wizard

    @staticmethod
    def label(graphics: str) -> str:
        return "OpenGL (WineD3D)" if graphics == "opengl" else "Vulkan (DXVK)"

    @staticmethod
    def probe(extra_env: dict[str, str] | None = None) -> tuple[str, str]:
        """("vulkan", "opengl" or "unknown", why).

        Runs engine/vulkan.py as a child process: loading a broken graphics driver can hang or crash the process that does it,
        and that must not be the wizard. `extra_env` overlays the child environment (for the player's GPU selection).
        """
        env = dict(os.environ)

        if extra_env:
            env.update(extra_env)

        pythonpath = str(Graphics.PACKAGE_ROOT)

        if env.get("PYTHONPATH"):
            pythonpath += os.pathsep + env["PYTHONPATH"]

        env["PYTHONPATH"] = pythonpath
        command = [sys.executable, "-m", "bfme_wizard.engine.vulkan"]

        try:
            done = subprocess.run(
                command, env=env, capture_output=True, text=True, timeout=Graphics.PROBE_TIMEOUT_SEC, check=False
            )
            out = done.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""

        backend, _, why = out.partition(" ")

        if backend not in ("vulkan", "opengl", "unknown") or not why:
            return "unknown", "could not check Vulkan"

        return backend, why


@dataclass(frozen=True)
class GraphicsCard:
    """One graphics card parsed from a line of `lspci -nn`."""

    slot: str
    kind: str
    name: str
    pci_id: str | None = None  # lowercase "vendor:device", e.g. "8086:9bc4"

    @property
    def vendor_id(self) -> str | None:
        return self.pci_id.partition(":")[0] if self.pci_id else None

    @property
    def is_nvidia(self) -> bool:
        return self.vendor_id == "10de" or "nvidia" in self.name.lower()

    @property
    def is_intel(self) -> bool:
        return self.vendor_id == "8086" or "intel" in self.name.lower()

    @property
    def is_amd(self) -> bool:
        lower = self.name.lower()
        return self.vendor_id == "1002" or "amd" in lower or "radeon" in lower or "ati]" in lower

    @property
    def is_root_bus(self) -> bool:
        """True for PCI bus 00 (e.g. '00:02.0' or '0000:00:02.0'), where Intel integrated GPUs sit."""
        parts = self.slot.split(":")
        bus = parts[1] if len(parts) == 3 else parts[0] if len(parts) == 2 else ""
        return bus == "00"


class GraphicsCards:
    """The graphics cards of this computer, as `lspci -nn` lists them. Read when made. Empty without `lspci`."""

    # The kinds of device lspci gives a graphics card: an ordinary one, a card that only renders (a laptop's NVIDIA card,
    # say), and one that only drives a screen.
    KINDS = re.compile(r"\b(VGA compatible controller|3D controller|Display controller)\b")
    PCI_ID = re.compile(r"\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]")
    # Tie-breaker when two non-NVIDIA VGA cards are both on non-root PCI buses (e.g. an AMD APU + discrete Radeon RX).
    DISCRETE_MESA_HINTS = re.compile(
        r"\b(radeon rx|radeon pro|navi|polaris|ellesmere|baffin|lexa|vega 10|vega 20|arc)\b",
        re.IGNORECASE,
    )
    TIMEOUT_SEC = 10

    def __init__(self) -> None:
        self.cards = self._read()
        self.names = [card.name for card in self.cards]
        self._integrated_mesa, self._dedicated_mesa = self._mesa_roles()

    def _run_lspci(self, lspci: str, *args: str) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run([lspci, *args], capture_output=True, text=True, timeout=self.TIMEOUT_SEC, check=False)
        except (OSError, subprocess.SubprocessError):
            return None

    def _read(self) -> list[GraphicsCard]:
        """Each graphics card, as `lspci -nn` lists it (falling back to plain `lspci` if `-nn` fails)."""
        lspci = shutil.which("lspci")

        if lspci is None:
            return []

        done = self._run_lspci(lspci, "-nn")

        if done is None:
            return []

        if done.returncode != 0:
            done = self._run_lspci(lspci)

            if done is None or done.returncode != 0:
                return []

        cards: list[GraphicsCard] = []

        for line in done.stdout.splitlines():
            match = self.KINDS.search(line)

            if match is None:
                continue

            slot = line.split(None, 1)[0]
            name = line.partition(": ")[2] or line
            ids = self.PCI_ID.findall(name)
            pci_id = f"{ids[-1][0].lower()}:{ids[-1][1].lower()}" if ids else None
            cards.append(GraphicsCard(slot=slot, kind=match.group(1), name=name, pci_id=pci_id))

        return cards

    def _mesa_roles(self) -> tuple[GraphicsCard | None, GraphicsCard | None]:
        """(integrated_mesa, dedicated_mesa) on multi-card systems when the roles can be identified unambiguously."""
        if self.count < 2:
            return None, None

        mesa = [card for card in self.cards if not card.is_nvidia]

        if not mesa:
            return None, None

        if self.has_nvidia:
            if len(mesa) == 1:
                return mesa[0], None

            integrated, _ = self._split_mesa(mesa)
            return integrated, None

        return self._split_mesa(mesa)

    @classmethod
    def _split_mesa(cls, mesa: list[GraphicsCard]) -> tuple[GraphicsCard | None, GraphicsCard | None]:
        if len(mesa) < 2:
            return None, None

        # 1. PCI bus 00 holds Intel integrated GPUs; discrete GPUs sit behind a PCIe root port (bus >= 01).
        on_root = [card for card in mesa if card.is_root_bus]
        off_root = [card for card in mesa if not card.is_root_bus]

        if len(on_root) == 1 and off_root:
            return on_root[0], (off_root[0] if len(off_root) == 1 else None)

        # 2. On hybrid laptops, a render-offload dGPU is often a Display or 3D controller while the iGPU is VGA.
        vga = [card for card in mesa if card.kind == "VGA compatible controller"]
        offload = [card for card in mesa if card.kind != "VGA compatible controller"]

        if len(vga) == 1 and offload:
            return vga[0], (offload[0] if len(offload) == 1 else None)

        # 3. Two non-root VGA cards (e.g. AMD APU + discrete Radeon RX): separate by discrete family name if clear.
        discrete = [card for card in mesa if cls.DISCRETE_MESA_HINTS.search(card.name)]
        other = [card for card in mesa if not cls.DISCRETE_MESA_HINTS.search(card.name)]

        if len(discrete) == 1 and len(other) == 1:
            return other[0], discrete[0]

        return None, None

    @property
    def count(self) -> int:
        return len(self.cards)

    @property
    def has_nvidia(self) -> bool:
        """Whether any detected graphics card is NVIDIA."""
        return any(card.is_nvidia for card in self.cards)

    @property
    def nvidia_offload(self) -> bool:
        """Whether to send the games to an NVIDIA card: only on a computer with more than one card, one of them
        NVIDIA."""
        return self.count > 1 and self.has_nvidia

    @property
    def integrated_mesa(self) -> GraphicsCard | None:
        """The integrated Mesa GPU on a multi-GPU computer, when it can be identified."""
        return self._integrated_mesa

    @property
    def dedicated_mesa(self) -> GraphicsCard | None:
        """The dedicated Mesa GPU on a non-NVIDIA multi-GPU computer, when it can be identified."""
        return self._dedicated_mesa
