// Standalone Vulkan bridge for the PAL host.
#include "context.hpp"
#include "device.hpp"
#include "gs_interface.hpp"
#include "thread_id.hpp"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <mutex>
#include <vector>

using namespace Vulkan;
using namespace ParallelGS;
#define API extern "C" __declspec(dllexport)

namespace {
constexpr ContextCreationFlags flags = CONTEXT_CREATION_ENABLE_PUSH_DESCRIPTOR_BIT |
                                       CONTEXT_CREATION_ENABLE_DESCRIPTOR_HEAP_BIT |
                                       CONTEXT_CREATION_ENABLE_DESCRIPTOR_BUFFER_BIT;

// GSInterface::vsync only exposes a 2x circuit, even with 16 samples.
// Access the sample planes in place. Explicit instantiation gives us typed
// member pointers without altering vendor headers or relying on ABI offsets.
struct RendererMember { friend auto member(RendererMember); };
struct BuffersMember { friend auto member(BuffersMember); };
template<class Tag, auto Field> struct Member {
    friend auto member(Tag) { return Field; }
};
template struct Member<RendererMember, &GSInterface::renderer>;
template struct Member<BuffersMember, &GSRenderer::buffers>;

unsigned requestedScale() {
    const char *s = std::getenv("KL_RENDER_SCALE");
    if (!s || *s < '1' || *s > '4' || s[1]) return 1;
    return unsigned(*s - '0');
}

constexpr uint32_t resolveCode[] = {
#include "resolve.inc"
};
struct Display {
    uint32_t fbp, fbw, psm, dbx, dby, width, height, scale;
};

struct Renderer {
    std::unique_ptr<Context> context;
    Device device;
    GSInterface gs;
    std::mutex lock;
    unsigned imageLeft[4]{};
    unsigned long long bytes = 0, frames = 0;
    bool profile = std::getenv("KL_GPU_PROFILE") != nullptr;
    unsigned scale = 1;
    Program *resolve = nullptr;
    BufferHandle scanout;

    GSOptions options() {
        GSOptions options{};
        scale = requestedScale();
        if (scale >= 3 && !device.supports_subgroup_size_log2(true, 4, 6)) {
            std::fprintf(stderr, "[GPU] 16 samples unsupported, using 2x\n");
            scale = 2;
        }
        if (scale > 1) {
            ResourceLayout layout{};
            layout.push_constant_size = sizeof(Display);
            layout.sets[0].storage_buffer_mask = 3;
            layout.sets[0].meta[0].array_size = layout.sets[0].meta[1].array_size = 1;
            resolve = device.request_program(resolveCode, sizeof(resolveCode), &layout);
            if (!resolve) {
                std::fprintf(stderr, "[GPU] scanout shader unavailable, using 1x\n");
                scale = 1;
            }
        }
        if (scale > 1) {
            options.super_sampling = scale == 2 ? SuperSampling::X4 : SuperSampling::X16;
            options.ordered_super_sampling = true;
            options.super_sampled_textures = true;
        }
        std::fprintf(stderr, "[GPU] render_scale=%ux ordered_samples=%u\n",
                     scale, unsigned(options.super_sampling));
        return options;
    }

    bool readDisplay(void *dst, const Display &d) {
        const VkDeviceSize size = VkDeviceSize(d.width) * d.height * 4;
        if (!scanout || scanout->get_create_info().size < size) {
            BufferCreateInfo info{};
            info.domain = BufferDomain::CachedHost;
            info.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
            info.size = size;
            scanout = device.create_buffer(info);
            if (!scanout) return false;
        }
        auto &renderer = gs.*member(RendererMember{});
        auto &vram = (renderer.*member(BuffersMember{})).gpu;
        // Skip the shadow copy used by GS itself. Only the live color, valid
        // mask and sample planes are accessible to the presentation dispatch.
        const VkDeviceSize planes = VkDeviceSize(scale == 2 ? 6 : 18) * 4194304;
        if (!vram || vram->get_create_info().size < planes) return false;
        auto cmd = device.request_command_buffer();
        cmd->barrier(VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_ACCESS_MEMORY_WRITE_BIT,
                     VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
        cmd->set_program(resolve);
        cmd->set_storage_buffer(0, 0, *vram, 0, planes);
        cmd->set_storage_buffer(0, 1, *scanout, 0, size);
        cmd->push_constants(&d, 0, sizeof(d));
        cmd->dispatch((d.width + 15) / 16, (d.height + 7) / 8, 1);
        cmd->barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                     VK_PIPELINE_STAGE_HOST_BIT, VK_ACCESS_HOST_READ_BIT);
        Fence fence;
        device.submit(cmd, &fence);
        if (!fence) return false;
        fence->wait();
        auto data = device.map_host_buffer(*scanout, MEMORY_ACCESS_READ_BIT, 0, size);
        if (!data) return false;
        std::memcpy(dst, data, size);
        device.unmap_host_buffer(*scanout, MEMORY_ACCESS_READ_BIT, 0, size);
        if (frames % 300 == 1)
            std::fprintf(stderr, "[GPU] scanout=%ux%u scale=%u fbp=%u fbw=%u psm=%u\n",
                         d.width, d.height, scale, d.fbp, d.fbw, d.psm);
        return true;
    }

    // Test the enabled features, not a marketing name or the Vulkan version.
    // Keep these aligned with GSRenderer::init, before it creates shader programs.
    bool ready() {
        const auto &f = device.get_device_features();
        const auto &p = device.get_gpu_properties();
        constexpr unsigned waves = VK_SUBGROUP_FEATURE_ARITHMETIC_BIT |
            VK_SUBGROUP_FEATURE_SHUFFLE_BIT | VK_SUBGROUP_FEATURE_VOTE_BIT |
            VK_SUBGROUP_FEATURE_BALLOT_BIT | VK_SUBGROUP_FEATURE_BASIC_BIT;
        bool ok = true;
        auto need = [&](bool yes, const char *name) {
            if (!yes) {
                std::fprintf(stderr, "[GPU] %s missing %s\n", p.deviceName, name);
                ok = false;
            }
        };
        need(f.vk12_features.descriptorIndexing, "descriptorIndexing");
        need(f.vk12_features.timelineSemaphore, "timelineSemaphore");
        need(f.vk12_features.bufferDeviceAddress, "bufferDeviceAddress");
        need(f.vk12_features.storageBuffer8BitAccess, "storageBuffer8BitAccess");
        need(f.vk11_features.storageBuffer16BitAccess, "storageBuffer16BitAccess");
        need(f.enabled_features.shaderInt16, "shaderInt16");
        need(f.vk12_features.scalarBlockLayout, "scalarBlockLayout");
        need((f.vk11_props.subgroupSupportedOperations & waves) == waves, "subgroup operations");
        need(device.supports_subgroup_size_log2(true, 2, 6), "compute full subgroup size control [4,64]");
        need(p.limits.maxComputeSharedMemorySize >= 32768, "32 KiB compute shared memory");
        return ok;
    }
};

Renderer *r = nullptr;

struct Candidate {
    unsigned index;
    VkPhysicalDeviceProperties props;
};

const char *kind(VkPhysicalDeviceType type) {
    switch (type) {
    case VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU: return "discrete";
    case VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU: return "integrated";
    case VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU: return "virtual";
    case VK_PHYSICAL_DEVICE_TYPE_CPU: return "cpu";
    default: return "other";
    }
}

int requestedIndex() {
    const char *s = std::getenv("KL_GPU_INDEX");
    if (!s || !*s) s = std::getenv("GRANITE_VULKAN_DEVICE_INDEX");
    if (!s || !*s) return -1;
    char *tail = nullptr;
    errno = 0;
    const long n = std::strtol(s, &tail, 10);
    if (errno || *tail || n < 0 || n > INT_MAX) {
        std::fprintf(stderr, "[GPU] invalid device index, using type preference\n");
        return -1;
    }
    return int(n);
}

std::unique_ptr<Context> makeContext() {
    auto context = std::make_unique<Context>();
    context->set_num_thread_indices(1);
    if (!context->init_instance(nullptr, 0, flags)) return {};
    return context;
}

std::vector<VkPhysicalDevice> enumerate(Context &context) {
    uint32_t count = 0;
    const auto instance = context.get_instance();
    if (vkEnumeratePhysicalDevices(instance, &count, nullptr) != VK_SUCCESS || !count) return {};
    std::vector<VkPhysicalDevice> devices(count);
    if (vkEnumeratePhysicalDevices(instance, &count, devices.data()) != VK_SUCCESS) return {};
    devices.resize(count);
    return devices;
}

int initialize(bool listOnly) {
    if (r) return listOnly ? 0 : 1;
    std::fprintf(stderr, "[GPU] portable-v1\n");
    if (!Context::init_loader(nullptr)) {
        std::fprintf(stderr, "[GPU] Vulkan loader unavailable\n");
        return 0;
    }
    auto context = makeContext();
    if (!context) {
        std::fprintf(stderr, "[GPU] Vulkan instance creation failed\n");
        return 0;
    }
    auto devices = enumerate(*context);
    std::vector<Candidate> candidates;
    const char *mode = std::getenv("KL_DEVICE");
    const bool integrated = mode && !std::strcmp(mode, "integrated");
    const int index = requestedIndex();
    for (unsigned i = 0; i < devices.size(); ++i) {
        VkPhysicalDeviceProperties p{};
        vkGetPhysicalDeviceProperties(devices[i], &p);
        std::fprintf(stderr, "[GPU] adapter index=%u type=%s vendor=%04x device=%04x api=%u.%u name=%s\n",
                     i, kind(p.deviceType), p.vendorID, p.deviceID, VK_VERSION_MAJOR(p.apiVersion),
                     VK_VERSION_MINOR(p.apiVersion), p.deviceName);
        candidates.push_back({i, p});
    }
    if (listOnly) return int(candidates.size());
    auto rank = [&](const Candidate &c) {
        if (index >= 0 && c.index == unsigned(index)) return 0;
        const auto type = c.props.deviceType;
        if (type == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return integrated ? 2 : 1;
        if (type == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU) return integrated ? 1 : 2;
        return type == VK_PHYSICAL_DEVICE_TYPE_CPU ? 4 : 3;
    };
    std::stable_sort(candidates.begin(), candidates.end(),
                     [&](const Candidate &a, const Candidate &b) { return rank(a) < rank(b); });
    if (index >= 0 && unsigned(index) >= devices.size())
        std::fprintf(stderr, "[GPU] index=%d unavailable, trying type preference\n", index);
    for (auto &candidate : candidates) {
        const auto &p = candidate.props;
        const unsigned i = candidate.index;
        if (!context) {
            // Vulkan handles belong to an instance. A failed initialization
            // leaves no handles or per-device extensions for the next try.
            context = makeContext();
            if (!context) break;
            devices = enumerate(*context);
        }
        if (i >= devices.size()) continue;
        VkPhysicalDeviceProperties current{};
        vkGetPhysicalDeviceProperties(devices[i], &current);
        if (current.vendorID != p.vendorID || current.deviceID != p.deviceID) continue;
        if (p.apiVersion < VK_API_VERSION_1_1 ||
            !context->init_device(devices[i], VK_NULL_HANDLE, nullptr, 0, flags)) {
            std::fprintf(stderr, "[GPU] adapter %u Vulkan device creation failed\n", i);
            context.reset();
            continue;
        }
        auto driver = std::make_unique<Renderer>();
        driver->context = std::move(context);
        driver->device.set_context(*driver->context);
        if (!driver->ready()) continue;
        driver->device.init_frame_contexts(3);
        auto options = driver->options();
        if (!driver->gs.init(&driver->device, options)) {
            std::fprintf(stderr, "[GPU] adapter %u GS initialization failed\n", i);
            continue;
        }
        if (mode && (integrated || !std::strcmp(mode, "discrete")) && std::strcmp(mode, kind(p.deviceType)))
            std::fprintf(stderr, "[GPU] %s unavailable or overridden, using %s\n", mode, kind(p.deviceType));
        std::fprintf(stderr, "[GPU] selected index=%u type=%s vendor=%04x name=%s\n",
                     i, kind(p.deviceType), p.vendorID, p.deviceName);
        std::fprintf(stderr, "[GPU] Vulkan %s\n", p.deviceName);
        r = driver.release();
        return 1;
    }
    std::fprintf(stderr, "[GPU] no compatible Vulkan adapter\n");
    return 0;
}
} // namespace

API int kl_start() {
    try { return initialize(false); }
    catch (...) { std::fprintf(stderr, "[GPU] initialization exception\n"); return 0; }
}

API int kl_list() {
    try { return initialize(true); }
    catch (...) { return 0; }
}

#include "packets.inc"

API int kl_scale() {
    return r ? int(r->scale) : 1;
}

// Called after kl_frame. Base is expressed in 8 KiB pages, stride in 64 pixels.
// Caller provides width * height * kl_scale()^2 * 4 bytes, tightly packed RGBA8.
API int kl_scaled(void *dst, unsigned fbp, unsigned fbw, unsigned psm,
                  unsigned x, unsigned y, unsigned width, unsigned height) {
    if (!r || r->scale == 1 || !dst || fbp > 511 || !fbw || fbw > 63 ||
        !width || width > 1024 || !height || height > 1024 || x > 2047 || y > 2047 ||
        (psm != 0 && psm != 1 && psm != 2 && psm != 10)) return 0;
    std::lock_guard<std::mutex> guard(r->lock);
    Util::register_thread_index(0);
    const unsigned s = r->scale;
    try {
        return r->readDisplay(dst, {fbp, fbw, psm, x, y, width*s, height*s, s}) ? int(s) : 0;
    } catch (...) {
        std::fprintf(stderr, "[GPU] scanout failed, using native snapshot\n");
        return 0;
    }
}

API void kl_frame(void *dst) {
    std::lock_guard<std::mutex> guard(r->lock);
    Util::register_thread_index(0);
    using Clock = std::chrono::steady_clock;
    constexpr unsigned size = 4 * 1024 * 1024;
    const auto start = r->profile ? Clock::now() : Clock::time_point{};
    r->gs.flush();
    auto data = dst ? r->gs.map_vram_read(0, size) : nullptr;
    const auto mapped = r->profile ? Clock::now() : Clock::time_point{};
    if (dst) std::memcpy(dst, data, size);
    r->device.next_frame_context();
    if (++r->frames % 300 == 1)
        std::fprintf(stderr, "[GPU] frame=%llu GIF=%llu\n", r->frames, r->bytes);
    if (r->profile) {
        const auto end = Clock::now();
        auto ms = [](auto d) { return std::chrono::duration<double, std::milli>(d).count(); };
        if (r->frames % 300 == 1 || ms(end - start) > 8)
            std::fprintf(stderr, "[GPU] frame=%llu sync_ms=%.2f copy_and_rotate_ms=%.2f\n",
                         r->frames, ms(mapped - start), ms(end - mapped));
    }
}

API void kl_stop() {
    if (r) {
        r->device.wait_idle();
        delete r;
        r = nullptr;
    }
}
