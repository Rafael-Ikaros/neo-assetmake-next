/* SPDX-License-Identifier: LGPL-3.0-or-later
 * AssetMaker strict libplacebo adapter. Public API contracts are pinned to
 * libplacebo v7.387.0 and VapourSynth R79/API4; see SOURCES.md.
 * No renderer is used: all image/intermediate/output textures are FLOAT32.
 */
#include <VapourSynth4.h>
#if defined(_MSC_VER) && !defined(__clang__)
#pragma warning(push)
#pragma warning(disable:4068) /* Upstream C config contains a GCC-only pragma. */
#endif
#include <libplacebo/config.h>
#include <libplacebo/vulkan.h>
#include <libplacebo/dispatch.h>
#include <libplacebo/colorspace.h>
#include <libplacebo/filters.h>
#include <libplacebo/shaders/custom.h>
#include <libplacebo/shaders/sampling.h>
#if defined(_MSC_VER) && !defined(__clang__)
#pragma warning(pop)
#endif
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "shared_gpu.h"

#if PL_MAJOR_VER != 7 || PL_API_VER != 387
#error "Build only against the reviewed libplacebo 7.387 API"
#endif

#define ABI_VERSION 1
#define MAX_TARGETS 8

typedef struct {
    VSNode *node;
    VSVideoInfo source, output;
    const VSAPI *api;
    int ravu, channels;
    float sx, sy, src_w, src_h;
    AssetmakerSharedGPU *owner;
    pl_gpu gpu;
    pl_dispatch dispatch;
    pl_fmt format;
    pl_tex input, temporary, output_tex;
    pl_tex targets[MAX_TARGETS];
    int num_targets;
    pl_shader_obj lut;
    const struct pl_hook *hook;
    float *upload, *download;
    size_t input_count, output_count;
    const char *error;
} Filter;

static bool set_error(Filter *d, const char *message) {
    d->error = message;
    return false;
}

static void release_targets(Filter *d) {
    for (int i = 0; i < d->num_targets; ++i)
        pl_tex_destroy(d->gpu, &d->targets[i]);
    d->num_targets = 0;
}

static void destroy(Filter *d) {
    if (!d) return;
    assetmaker_gpu_lock();
    if (d->hook) pl_mpv_user_shader_destroy(&d->hook);
    if (d->gpu) {
        release_targets(d);
        pl_tex_destroy(d->gpu, &d->input);
        pl_tex_destroy(d->gpu, &d->temporary);
        pl_tex_destroy(d->gpu, &d->output_tex);
    }
    pl_shader_obj_destroy(&d->lut);
    pl_dispatch_destroy(&d->dispatch);
    assetmaker_gpu_release_locked(d->owner);
    d->owner = NULL;
    d->gpu = NULL;
    assetmaker_gpu_unlock();
    // freeNode can synchronously destroy an upstream native Filter. Never hold
    // the non-recursive GPU gate across this call.
    if (d->node) d->api->freeNode(d->node);
    free(d->upload);
    free(d->download);
    free(d);
}

static bool allocate_texture(Filter *d, pl_tex *target, int width, int height) {
    if (width <= 0 || height <= 0 || (uint32_t)width > d->gpu->limits.max_tex_2d_dim ||
        (uint32_t)height > d->gpu->limits.max_tex_2d_dim)
        return set_error(d, "assetmaker_placebo: invalid hook/texture dimensions");
    struct pl_tex_params params = {
        .w = width, .h = height, .format = d->format,
        .sampleable = true, .renderable = true,
        .host_writable = true, .host_readable = true,
    };
    if (!pl_tex_recreate(d->gpu, target, &params))
        return set_error(d, "assetmaker_placebo: FLOAT32 texture allocation failed");
    return true;
}

static pl_tex hook_target(void *opaque, int width, int height) {
    Filter *d = opaque;
    if (d->num_targets == MAX_TARGETS) {
        set_error(d, "assetmaker_placebo: unexpected number of hook passes");
        return NULL;
    }
    pl_tex target = NULL;
    if (!allocate_texture(d, &target, width, height)) return NULL;
    d->targets[d->num_targets++] = target;
    return target;
}

static bool initialize(Filter *d) {
    // Caller holds the GPU gate through initialization and hook parsing.
    d->owner = assetmaker_gpu_acquire_locked(&d->error);
    if (!d->owner) return false;
    d->gpu = d->owner->gpu;
    d->dispatch = pl_dispatch_create(d->owner->log, d->gpu);
    if (!d->dispatch) return set_error(d, "assetmaker_placebo: dispatch initialization failed");
    if ((uint32_t)d->source.width > d->gpu->limits.max_tex_2d_dim ||
        (uint32_t)d->source.height > d->gpu->limits.max_tex_2d_dim ||
        (uint32_t)d->output.width > d->gpu->limits.max_tex_2d_dim ||
        (uint32_t)d->output.height > d->gpu->limits.max_tex_2d_dim)
        return set_error(d, "assetmaker_placebo: dimensions exceed device texture limits");
    d->format = pl_find_fmt(d->gpu, PL_FMT_FLOAT, d->channels, 32, 32,
        PL_FMT_CAP_SAMPLEABLE | PL_FMT_CAP_LINEAR | PL_FMT_CAP_RENDERABLE | PL_FMT_CAP_HOST_READABLE);
    if (!d->format || d->format->type != PL_FMT_FLOAT ||
        d->format->texel_size != d->channels * sizeof(float))
        return set_error(d, "assetmaker_placebo: exact FLOAT32 texture format unavailable; no fallback");
    for (int i = 0; i < d->channels; ++i) {
        if (d->format->component_depth[i] < 32 || d->format->host_bits[i] != 32)
            return set_error(d, "assetmaker_placebo: insufficient floating texture precision");
    }
    return allocate_texture(d, &d->input, d->source.width, d->source.height);
}

static double source_value(Filter *d, const VSFrame *frame, int plane, int x, int y) {
    const uint8_t *row = d->api->getReadPtr(frame, plane) + y * d->api->getStride(frame, plane);
    if (d->source.format.sampleType == stFloat) return ((const float *)row)[x];
    if (d->source.format.bitsPerSample == 16) return ((const uint16_t *)row)[x] / 65535.0;
    return row[x] / 255.0;
}

static bool upload_frame(Filter *d, const VSFrame *frame) {
    // Raw signal domain: no frame-wide affine transform or remote-extremum
    // dependence. Only the shader's local AR segment remaps its neighborhood.
    for (int y = 0; y < d->source.height; ++y)
        for (int x = 0; x < d->source.width; ++x) {
            size_t index = ((size_t)y * d->source.width + x) * d->channels;
            for (int c = 0; c < d->channels; ++c) {
                if (d->ravu && c == 3) {
                    d->upload[index + c] = 1.0f;
                    continue;
                }
                int plane = d->source.format.numPlanes == 1 ? 0 : c;
                double value = source_value(d, frame, plane, x, y);
                if (!isfinite(value)) return set_error(d, "assetmaker_placebo: non-finite float input");
                if (d->ravu && fabs(value) > 1e8)
                    return set_error(d, "assetmaker_placebo: RAVU classifier magnitude exceeds certified float bound");
                d->upload[index + c] = (float)value;
            }
        }
    struct pl_tex_transfer_params transfer = {.tex = d->input, .ptr = d->upload};
    if (!pl_tex_upload(d->gpu, &transfer))
        return set_error(d, "assetmaker_placebo: GPU upload failed");
    return true;
}

static bool execute_ravu(Filter *d, pl_tex *rendered) {
    // Public custom_mpv contract: NONE means WHEN/BIND did not run. TEX is
    // produced only after a successful dispatch (v7.387.0 lines 1522-1581).
    if (d->hook->reset) d->hook->reset(d->hook->priv);
    release_targets(d);
    struct pl_color_repr repr = {.sys = PL_COLOR_SYSTEM_RGB, .levels = PL_COLOR_LEVELS_FULL};
    struct pl_color_space color = {.primaries = PL_COLOR_PRIM_BT_709, .transfer = PL_COLOR_TRC_LINEAR};
    struct pl_hook_params params = {
        .gpu = d->gpu, .dispatch = d->dispatch, .get_tex = hook_target, .priv = d,
        .stage = PL_HOOK_RGB, .tex = d->input,
        .rect = {0, 0, d->source.width, d->source.height},
        .repr = repr, .color = color, .components = 4,
        .orig_repr = &repr, .orig_color = &color,
        .src_rect = {0, 0, d->source.width, d->source.height},
        .dst_rect = {0, 0, d->output.width, d->output.height},
    };
    struct pl_hook_res result = d->hook->hook(d->hook->priv, &params);
    if (result.failed || result.output != PL_HOOK_SIG_TEX || !result.tex)
        return set_error(d, "assetmaker_placebo: RAVU hook failed or did not execute (WHEN/BIND)");
    bool owned = false;
    for (int i = 0; i < d->num_targets; ++i) owned |= d->targets[i] == result.tex;
    if (!owned || d->num_targets != 1 || result.tex->params.format != d->format ||
        result.tex->params.w != d->output.width || result.tex->params.h != d->output.height)
        return set_error(d, "assetmaker_placebo: invalid hook target/format/geometry");
    *rendered = result.tex;
    return true;
}

static bool sample_pass(Filter *d, pl_tex input, pl_tex output, struct pl_rect2df rect) {
    pl_shader shader = pl_dispatch_begin(d->dispatch);
    if (!shader) return set_error(d, "assetmaker_placebo: shader dispatch begin failed");
    struct pl_sample_src src = {
        .tex = input, .rect = rect, .address_mode = PL_TEX_ADDRESS_CLAMP,
        .new_w = output->params.w, .new_h = output->params.h,
    };
    struct pl_sample_filter_params filter = {
        .filter = pl_filter_hermite, .no_compute = true, .no_widening = false, .lut = &d->lut,
    };
    if (!pl_shader_sample_ortho2(shader, &src, &filter)) {
        pl_dispatch_abort(d->dispatch, &shader);
        return set_error(d, "assetmaker_placebo: widened Hermite sampling failed");
    }
    struct pl_dispatch_params params = {.shader = &shader, .target = output};
    if (!pl_dispatch_finish(d->dispatch, &params)) {
        pl_dispatch_abort(d->dispatch, &shader);
        return set_error(d, "assetmaker_placebo: Hermite dispatch failed");
    }
    return true;
}

static bool execute_hermite(Filter *d, pl_tex *rendered) {
    if (!allocate_texture(d, &d->temporary, d->source.width, d->output.height) ||
        !allocate_texture(d, &d->output_tex, d->output.width, d->output.height)) return false;
    struct pl_rect2df vertical = {0, d->sy, d->source.width, d->sy + d->src_h};
    struct pl_rect2df horizontal = {d->sx, 0, d->sx + d->src_w, d->output.height};
    if (!sample_pass(d, d->input, d->temporary, vertical) ||
        !sample_pass(d, d->temporary, d->output_tex, horizontal)) return false;
    *rendered = d->output_tex;
    return true;
}

static VSFrame *download_frame(Filter *d, pl_tex texture, const VSFrame *source, VSCore *core) {
    struct pl_tex_transfer_params transfer = {.tex = texture, .ptr = d->download};
    if (!pl_tex_download(d->gpu, &transfer)) {
        set_error(d, "assetmaker_placebo: GPU download failed");
        return NULL;
    }
    VSFrame *out = d->api->newVideoFrame(&d->output.format, d->output.width,
                                       d->output.height, source, core);
    if (!out) {
        set_error(d, "assetmaker_placebo: output frame allocation failed");
        return NULL;
    }
    for (int p = 0; p < d->output.format.numPlanes; ++p)
        for (int y = 0; y < d->output.height; ++y) {
            uint8_t *row = d->api->getWritePtr(out, p) + y * d->api->getStride(out, p);
            for (int x = 0; x < d->output.width; ++x) {
                size_t index = ((size_t)y * d->output.width + x) * d->channels;
                double value = d->download[index + (d->ravu ? p : 0)];
                if (!isfinite(value) || (d->output.format.sampleType == stFloat && fabs(value) > FLT_MAX)) {
                    d->api->freeFrame(out);
                    set_error(d, "assetmaker_placebo: non-finite/unrepresentable float output");
                    return NULL;
                }
                if (d->output.format.sampleType == stFloat) ((float *)row)[x] = (float)value;
                else {
                    double high = d->output.format.bitsPerSample == 16 ? 65535.0 : 255.0;
                    double code = round(fmax(0.0, fmin(1.0, value)) * high);
                    if (d->output.format.bitsPerSample == 16) ((uint16_t *)row)[x] = (uint16_t)code;
                    else row[x] = (uint8_t)code;
                }
            }
        }
    VSMap *props = d->api->getFramePropertiesRW(out);
    d->api->mapSetInt(props, "_AssetMakerNativeABI", ABI_VERSION, maReplace);
    if (d->ravu) d->api->mapSetInt(props, "_AssetMakerHookDispatches", 1, maReplace);
    return out;
}

static const VSFrame *VS_CC get_frame(int n, int reason, void *instance, void **frame_data,
                                      VSFrameContext *ctx, VSCore *core, const VSAPI *api) {
    (void)frame_data;
    Filter *d = instance;
    if (reason == arInitial) {
        api->requestFrameFilter(n, d->node, ctx);
        return NULL;
    }
    if (reason != arAllFramesReady) return NULL;
    const VSFrame *source = api->getFrameFilter(n, d->node, ctx);
    if (!source) {
        api->setFilterError("assetmaker_placebo: source frame unavailable", ctx);
        return NULL;
    }
    d->error = NULL;
    int field_error = 0;
    int64_t field_based = api->mapGetInt(api->getFramePropertiesRO(source), "_FieldBased", 0, &field_error);
    if (!field_error && field_based != 0) {
        api->freeFrame(source);
        api->setFilterError("assetmaker_placebo: input must be progressive or explicitly separated fields", ctx);
        return NULL;
    }
    // VS requests are resolved before entering the shared device gate.
    assetmaker_gpu_lock();
    pl_dispatch_reset_frame(d->dispatch);
    pl_tex rendered = NULL;
    VSFrame *out = NULL;
    if (upload_frame(d, source) &&
        (d->ravu ? execute_ravu(d, &rendered) : execute_hermite(d, &rendered)))
        out = download_frame(d, rendered, source, core);
    assetmaker_gpu_unlock();
    api->freeFrame(source);
    if (!out) api->setFilterError(d->error ? d->error : "assetmaker_placebo: native frame failure", ctx);
    return out;
}

static void VS_CC free_filter(void *instance, VSCore *core, const VSAPI *api) {
    (void)core; (void)api;
    destroy(instance);
}

static void VS_CC capabilities(const VSMap *in, VSMap *out, void *user, VSCore *core, const VSAPI *api) {
    (void)in; (void)user; (void)core;
    api->mapSetInt(out, "abi", ABI_VERSION, maReplace);
    api->mapSetInt(out, "strict_dispatch", 1, maReplace);
    api->mapSetInt(out, "float32_textures", 1, maReplace);
    api->mapSetInt(out, "renderer_bypass", 1, maReplace);
    api->mapSetInt(out, "raw_signal", 1, maReplace);
    api->mapSetInt(out, "hermite_widening", 1, maReplace);
    AssetmakerGPUStats stats = assetmaker_gpu_stats();
    api->mapSetInt(out, "shared_gpu", 1, maReplace);
    api->mapSetInt(out, "gpu_references", (int64_t)stats.references, maReplace);
    api->mapSetInt(out, "gpu_creations", (int64_t)stats.creations, maReplace);
    api->mapSetInt(out, "gpu_destructions", (int64_t)stats.destructions, maReplace);
    api->mapSetData(out, "libplacebo_version", pl_version(), -1, dtUtf8, maReplace);
}

static void VS_CC create(const VSMap *in, VSMap *out, void *user, VSCore *core, const VSAPI *api) {
    Filter *d = calloc(1, sizeof(*d));
    if (!d) { api->mapSetError(out, "assetmaker_placebo: allocation failed"); return; }
    d->api = api; d->ravu = (intptr_t)user == 1;
    int error = 0;
    bool gpu_locked = false;
    d->node = api->mapGetNode(in, "clip", 0, &error);
    if (error || !d->node) { d->error = "assetmaker_placebo: missing clip"; goto fail; }
    d->source = d->output = *api->getVideoInfo(d->node);
    VSVideoFormat fmt = d->source.format;
    if (fmt.colorFamily == cfUndefined || d->source.width <= 0 || d->source.height <= 0) {
        d->error = "assetmaker_placebo: constant format/dimensions required"; goto fail;
    }
    if (d->ravu) {
        if (fmt.sampleType != stFloat || fmt.bitsPerSample != 32 ||
            (fmt.colorFamily != cfRGB && fmt.colorFamily != cfGray)) {
            d->error = "assetmaker_placebo: RavuFloat requires RGBS or GRAYS"; goto fail;
        }
    } else if (fmt.colorFamily != cfGray ||
               !((fmt.sampleType == stFloat && fmt.bitsPerSample == 32) ||
                 (fmt.sampleType == stInteger && (fmt.bitsPerSample == 8 || fmt.bitsPerSample == 16)))) {
        d->error = "assetmaker_placebo: Resample requires GRAY8/16 or GRAYS"; goto fail;
    }
    d->output.width = (int)api->mapGetIntSaturated(in, "width", 0, &error);
    if (error || d->output.width <= 0) { d->error = "assetmaker_placebo: invalid width"; goto fail; }
    d->output.height = (int)api->mapGetIntSaturated(in, "height", 0, &error);
    if (error || d->output.height <= 0) { d->error = "assetmaker_placebo: invalid height"; goto fail; }
    if (d->ravu && (d->output.width < d->source.width || d->output.height < d->source.height ||
        (d->output.width == d->source.width && d->output.height == d->source.height))) {
        d->error = "assetmaker_placebo: RAVU is an upscaler, not a downscaler"; goto fail;
    }
    d->src_w = (float)api->mapGetFloat(in, "src_width", 0, &error);
    if (error) d->src_w = d->source.width;
    d->src_h = (float)api->mapGetFloat(in, "src_height", 0, &error);
    if (error) d->src_h = d->source.height;
    d->sx = (float)api->mapGetFloat(in, "sx", 0, &error);
    if (error) d->sx = 0;
    d->sy = (float)api->mapGetFloat(in, "sy", 0, &error);
    if (error) d->sy = 0;
    if (!isfinite(d->src_w) || !isfinite(d->src_h) || !isfinite(d->sx) || !isfinite(d->sy) ||
        d->src_w <= 0 || d->src_h <= 0) { d->error = "assetmaker_placebo: invalid source rectangle"; goto fail; }
    if (!d->ravu) {
        if (d->output.width > d->source.width || d->output.height > d->source.height) {
            d->error = "assetmaker_placebo: Hermite is restricted to non-growing axes"; goto fail;
        }
        double antiring = api->mapGetFloat(in, "antiring", 0, &error);
        if (!error && (!isfinite(antiring) || antiring != 0)) {
            d->error = "assetmaker_placebo: Hermite antiring must be zero"; goto fail;
        }
        const char *filter = api->mapGetData(in, "filter", 0, &error);
        if (error || strcmp(filter, "hermite")) { d->error = "assetmaker_placebo: only widened Hermite is supported"; goto fail; }
        const char *flags[] = {"linearize", "sigmoidize"};
        for (int i = 0; i < 2; ++i) {
            int value = api->mapGetIntSaturated(in, flags[i], 0, &error);
            if (!error && value) { d->error = "assetmaker_placebo: raw numerical resampling required"; goto fail; }
        }
    }
    d->channels = d->ravu ? 4 : 1;
    if ((size_t)d->source.width > SIZE_MAX / (size_t)d->source.height / d->channels / sizeof(float) ||
        (size_t)d->output.width > SIZE_MAX / (size_t)d->output.height / d->channels / sizeof(float)) {
        d->error = "assetmaker_placebo: buffer size overflow"; goto fail;
    }
    d->input_count = (size_t)d->source.width * d->source.height * d->channels;
    d->output_count = (size_t)d->output.width * d->output.height * d->channels;
    d->upload = malloc(d->input_count * sizeof(float));
    d->download = malloc(d->output_count * sizeof(float));
    if (!d->upload || !d->download) { d->error = "assetmaker_placebo: host buffer allocation failed"; goto fail; }
    assetmaker_gpu_lock();
    gpu_locked = true;
    if (!initialize(d)) goto fail;
    if (d->ravu) {
        const char *text = api->mapGetData(in, "shader_s", 0, &error);
        int size = api->mapGetDataSize(in, "shader_s", 0, &error);
        if (error || !text || size <= 0 || size > 16*1024*1024 || memchr(text, 0, size)) {
            d->error = "assetmaker_placebo: invalid shader text"; goto fail;
        }
        d->hook = pl_mpv_user_shader_parse(d->gpu, text, size);
        if (!d->hook || d->hook->input != PL_HOOK_SIG_TEX || d->hook->stages != PL_HOOK_RGB) {
            d->error = "assetmaker_placebo: MAIN-only texture hook parse/contract failed"; goto fail;
        }
    }
    assetmaker_gpu_unlock();
    gpu_locked = false;
    VSFilterDependency dependency = {d->node, rpStrictSpatial};
    // fmParallelRequests serializes this node's arAllFramesReady. The module
    // gate additionally serializes GPU work/lifetime across all Filter nodes;
    // dispatch, hook, textures, LUT, and host buffers remain node-owned.
    api->createVideoFilter(out, d->ravu ? "RavuFloat" : "Resample", &d->output,
        get_frame, free_filter, fmParallelRequests, &dependency, 1, d, core);
    return;
fail:
    if (gpu_locked) assetmaker_gpu_unlock();
    api->mapSetError(out, d->error ? d->error : "assetmaker_placebo: initialization failure");
    destroy(d);
}

VS_EXTERNAL_API(void) VapourSynthPluginInit2(VSPlugin *plugin, const VSPLUGINAPI *api) {
    api->configPlugin("org.assetmaker.placebo.strict", "assetmaker_placebo",
        "Strict FLOAT32 RAVU/Hermite adapter", VS_MAKE_VERSION(1,0), VAPOURSYNTH_API_VERSION, 0, plugin);
    api->registerFunction("Capabilities", "", "abi:int;strict_dispatch:int;float32_textures:int;renderer_bypass:int;"
        "raw_signal:int;hermite_widening:int;libplacebo_version:data;shared_gpu:int;"
        "gpu_references:int;gpu_creations:int;gpu_destructions:int;", capabilities, NULL, plugin);
    api->registerFunction("RavuFloat", "clip:vnode;width:int;height:int;shader_s:data;", "clip:vnode;",
        create, (void *)(intptr_t)1, plugin);
    api->registerFunction("Resample", "clip:vnode;width:int;height:int;filter:data;src_width:float:opt;src_height:float:opt;"
        "sx:float:opt;sy:float:opt;linearize:int:opt;sigmoidize:int:opt;antiring:float:opt;", "clip:vnode;",
        create, NULL, plugin);
}
