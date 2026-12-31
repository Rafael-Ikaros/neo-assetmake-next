/* SPDX-License-Identifier: LGPL-3.0-or-later
 * One Vulkan owner per loaded plugin module. No Filter/VSCore in log_priv.
 * All acquire/release/GPU API work must hold the same non-recursive gate.
 */
#ifndef ASSETMAKER_SHARED_GPU_H
#define ASSETMAKER_SHARED_GPU_H
#define WIN32_LEAN_AND_MEAN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#if defined(_MSC_VER) && !defined(__clang__)
#pragma warning(push)
#pragma warning(disable:4068)
#endif
#include <libplacebo/log.h>
#include <libplacebo/vulkan.h>
#if defined(_MSC_VER) && !defined(__clang__)
#pragma warning(pop)
#endif
#include <stddef.h>
#include <stdint.h>

typedef struct {
    pl_log log;
    pl_vulkan vk;
    pl_gpu gpu;
    size_t references;
} AssetmakerSharedGPU;

typedef struct {
    size_t references;
    uint64_t creations;
    uint64_t destructions;
} AssetmakerGPUStats;

void assetmaker_gpu_lock(void);
void assetmaker_gpu_unlock(void);
AssetmakerSharedGPU *assetmaker_gpu_acquire_locked(const char **error);
int assetmaker_gpu_release_locked(AssetmakerSharedGPU *owner);
AssetmakerGPUStats assetmaker_gpu_stats(void);
#endif
