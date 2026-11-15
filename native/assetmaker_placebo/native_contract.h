/* SPDX-License-Identifier: LGPL-3.0-or-later */
#ifndef ASSETMAKER_NATIVE_CONTRACT_H
#define ASSETMAKER_NATIVE_CONTRACT_H
#include <string.h>

/* libplacebo version.py: clean tag checkout includes git describe in parens;
 * release archives have only project_version_pretty. No prefix acceptance:
 * other versions, commits beyond the tag, dirty or local suffixes are refused.
 */
static inline int assetmaker_supported_libplacebo(const char *version) {
    return version && (!strcmp(version, "v7.387.0") || !strcmp(version, "7.387.0") ||
                       !strcmp(version, "v7.387.0 (v7.387.0)"));
}
#endif
