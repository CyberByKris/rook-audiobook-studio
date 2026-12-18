from __future__ import annotations

from dataclasses import dataclass

from .errors import ConfigurationError


@dataclass(frozen=True)
class Capability:
    id: str
    implementation: str
    validation: str


REGISTRY = {
    item.id: item for item in (
        Capability("measure", "inventory.measure_audio / mastering.measure_presentation", "independent decoded-output measurement"),
        Capability("true_peak_manage", "mastering.plan_true_peak + FFmpeg volume/alimiter", "decoded true-peak ceiling"),
        Capability("resample", "FFmpeg aresample", "output sample-rate probe"),
        Capability("mix_channels", "FFmpeg pan/aformat", "output channel probe and presentation measurement"),
        Capability("encode", "FFmpeg selected codec", "codec/bitrate/packet validation"),
        Capability("metadata", "FFmpeg metadata mapping", "output metadata probe"),
        Capability("chapters", "FFmetadata chapter mux", "chapter title/timing probe"),
        Capability("artwork", "attached-picture mux", "attached-picture probe"),
        Capability("concat", "FFmpeg concat demuxer", "decoded duration and ordered chapters"),
    )
}


def require_capabilities(operations: set[str]) -> None:
    unsupported = sorted(operations - set(REGISTRY))
    if unsupported:
        raise ConfigurationError(f"Declared operations have no implementation: {unsupported}")


def capability_matrix() -> list[dict[str, str]]:
    return [vars(REGISTRY[key]) for key in sorted(REGISTRY)]
