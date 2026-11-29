"""Split a mixed patch list into Legacy and NewX families.

crimera/piko ships one bundle holding patches for two different app lines under
the same package: the old Twitter app and the new X app ("NewX"). Patches meant
for one line do not apply to the other, so the patch picker shows one family at a
time. The bundle itself is the source of truth:

* a patch named "NewX..." is a NewX patch, and its compatible versions define
  which app versions belong to the NewX line;
* every other patch is Legacy, unless its compatible versions also reach the NewX
  line (a shared patch), in which case it belongs to both families.

Bundles without a "NewX" patch return no families, so other sources are untouched.
"""

from typing import Dict, Iterable, List, Mapping

LEGACY = "Legacy"
NEWX = "NewX"
FAMILIES = (LEGACY, NEWX)


def is_newx_name(name: str) -> bool:
    return name.lower().startswith("newx")


def split_families(
    names: Iterable[str],
    patch_versions: Mapping[str, List[str]],
) -> Dict[str, List[str]]:
    """Return {family: [patch names]} or {} when the list has a single family.

    ``patch_versions`` maps patch name to its compatible app versions. When it is
    empty (metadata generated before versions were recorded) only the name decides
    and shared patches land in Legacy.
    """
    names = list(names)
    newx = [n for n in names if is_newx_name(n)]
    other = [n for n in names if not is_newx_name(n)]
    if not newx or not other:
        return {}

    newx_versions = {v for n in newx for v in patch_versions.get(n, [])}
    legacy: List[str] = []
    shared_newx: List[str] = []
    for n in other:
        versions = set(patch_versions.get(n, []))
        if not patch_versions:
            legacy.append(n)
            continue
        if not versions:  # no version info: assume it works everywhere
            legacy.append(n)
            shared_newx.append(n)
            continue
        if versions - newx_versions:
            legacy.append(n)
        if versions & newx_versions:
            shared_newx.append(n)

    return {LEGACY: legacy, NEWX: newx + shared_newx}
