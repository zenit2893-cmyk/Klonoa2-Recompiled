"""Generate a private GS renderer with opt-in scheduling for low-power adapters."""

OPTIONS = r"""
#include <cstdio>
#include <cstdlib>
#include <cstring>
namespace {
bool klEco() {
    static const char *env = std::getenv("KL_ECO");
    static const bool enabled = env && std::strcmp(env, "1") == 0;
    return enabled;
}
unsigned klFlushPrimitives() {
    if (!klEco()) return 4096;
    static const char *count = std::getenv("KL_ECO_PRIMS");
    static const int value = count ? std::atoi(count) : 0;
    return value >= 512 && value <= 8192 ? unsigned(value) : 2048u;
}
bool klWave32(Vulkan::Device *dev) {
    static const char *value = std::getenv("KL_ECO_WAVE32");
    return klEco() && (!value || std::strcmp(value, "0") != 0) &&
           dev->get_gpu_properties().vendorID == 0x1002 &&
           dev->supports_subgroup_size_log2(true, 5, 5);
}
}
"""


def generate(src, dest):
    source = src.read_text(encoding="utf-8")

    def replace(token, value):
        nonlocal source
        if source.count(token) != 1:
            raise RuntimeError(f"Unexpected parallel-gs source near {token}")
        source = source.replace(token, value)

    marker = "namespace ParallelGS\n{"
    replace(marker, OPTIONS + marker)
    replace(
        "stats.num_primitives >= MinimumPrimitivesForFlush",
        "stats.num_primitives >= klFlushPrimitives()",
    )
    replace(
        "kick_compilation_tasks();",
        r"""if (klEco())
        std::fprintf(stderr, "[GPU] ECO prims=%u wave32=%d\n", klFlushPrimitives(), int(klWave32(device)));
    kick_compilation_tasks();""",
    )
    # Avoid warming unused SSAA variants on low-power devices in native mode.
    marker = "for (auto &feedback : feedbacks)"
    replace(marker, """if (klEco() && (rates.sample_x || rates.sample_y)) {
            const char *scale = std::getenv("KL_RENDER_SCALE");
            if (!scale || *scale < '2' || *scale > '4' || scale[1]) continue;
        }
        """ + marker)
    # Keep shader warm-up and actual dispatch in sync.
    marker = (
        "if (device->supports_subgroup_size_log2(true, subgroup_config.lo, subgroup_config.hi))"
    )
    replace(
        marker,
        """if (klWave32(device))
                cmd->set_subgroup_size_log2(true, 5, 5);
            else """
        + marker,
    )
    marker = "// If device has wave64, we always use it."
    replace(marker, "if (klWave32(device)) break;\n" + marker)
    marker = "// Prefer Wave64 if we can get away with it."
    replace(
        marker,
        """if (klWave32(device))
        cmd.set_subgroup_size_log2(true, 5, 5);
    else """
        + marker,
    )
    dest.write_text(source, encoding="utf-8")
