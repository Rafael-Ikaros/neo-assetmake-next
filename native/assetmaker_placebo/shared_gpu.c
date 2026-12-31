/* SPDX-License-Identifier: LGPL-3.0-or-later */
#include "shared_gpu.h"
#include "native_contract.h"
#include <libplacebo/config.h>
#include <limits.h>
#include <string.h>

/* The gate also serializes per-node GPU work and destruction. It is never
 * acquired by a libplacebo callback or while requesting/freeing VS nodes. */
static SRWLOCK gate = SRWLOCK_INIT;
static AssetmakerSharedGPU shared;
static uint64_t creations, destructions;

void assetmaker_gpu_lock(void) { AcquireSRWLockExclusive(&gate); }
void assetmaker_gpu_unlock(void) { ReleaseSRWLockExclusive(&gate); }

static void owner_log(void *opaque, enum pl_log_level level, const char *message) {
    (void)opaque;
    /* No VSCore/Filter pointer, VS callback, or lock reentry. This callback can
     * run on driver threads and remains valid through final Vulkan teardown. */
    if (level <= PL_LOG_WARN) {
        OutputDebugStringA("assetmaker_placebo: ");
        OutputDebugStringA(message);
        OutputDebugStringA("\n");
    }
}

AssetmakerSharedGPU *assetmaker_gpu_acquire_locked(const char **error) {
    if (shared.references) {
        if (shared.references == SIZE_MAX) {
            *error = "assetmaker_placebo: shared GPU reference overflow";
            return NULL;
        }
        ++shared.references;
        return &shared;
    }
    if (!assetmaker_supported_libplacebo(pl_version())) {
        *error = "assetmaker_placebo: unreviewed/dirty libplacebo runtime version";
        return NULL;
    }
#if !defined(PL_HAVE_VULKAN) || !defined(PL_HAVE_VK_PROC_ADDR)
    *error = "assetmaker_placebo: SDK requires Vulkan and vk-proc-addr support";
    return NULL;
#endif
    struct pl_log_params logs = {.log_cb = owner_log, .log_level = PL_LOG_WARN};
    shared.log = pl_log_create(PL_API_VER, &logs);
    if (!shared.log) {
        *error = "assetmaker_placebo: log initialization failed";
        return NULL;
    }
    struct pl_vulkan_params params = pl_vulkan_default_params;
    params.allow_software = true;
    shared.vk = pl_vulkan_create(shared.log, &params);
    if (!shared.vk || !shared.vk->gpu) {
        pl_vulkan_destroy(&shared.vk);
        pl_log_destroy(&shared.log);
        memset(&shared, 0, sizeof(shared));
        *error = "assetmaker_placebo: Vulkan initialization failed";
        return NULL;
    }
    shared.gpu = shared.vk->gpu;
    shared.references = 1;
    ++creations;
    return &shared;
}

int assetmaker_gpu_release_locked(AssetmakerSharedGPU *owner) {
    if (!owner) return 1;
    if (owner != &shared || !shared.references) return 0;
    if (--shared.references) return 1;
    /* All node resources have already been destroyed. Explicitly drain before
     * destroying the device; log outlives Vulkan and has no VS lifetime ties. */
    pl_gpu_finish(shared.gpu);
    pl_vulkan_destroy(&shared.vk);
    pl_log_destroy(&shared.log);
    memset(&shared, 0, sizeof(shared));
    ++destructions;
    return 1;
}

AssetmakerGPUStats assetmaker_gpu_stats(void) {
    assetmaker_gpu_lock();
    AssetmakerGPUStats stats = {shared.references, creations, destructions};
    assetmaker_gpu_unlock();
    return stats;
}
