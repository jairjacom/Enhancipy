/*
 * enhancipy-reseam launcher
 * Copyright (C) 2026 EnhanciPy contributors
 * Copyright (C) 2026 Reseam contributors (applies to the Reseam SDK this program links against)
 *
 * This program is free software: you can redistribute it and/or modify it under
 * the terms of the GNU Affero General Public License as published by the Free
 * Software Foundation, either version 3 of the License, or (at your option) any
 * later version. It is distributed WITHOUT ANY WARRANTY. See LICENSE and NOTICE.
 *
 * This program is not Reseam and is not endorsed by the Reseam project.
 */
package app.enhancipy.launcher;

import app.reseam.sdk.OptionValue;
import app.reseam.sdk.PatchPreset;
import app.reseam.sdk.PatchSelection;

import java.util.List;
import java.util.Map;

/** Engines 1.8 and newer; null profiles leaves the engine's default. EnhanciPy compiles exactly one of these, chosen by engine version. */
final class Selections {
    private Selections() {}

    /** Only the ids EnhanciPy sends are enabled; the bundle's own presets are not used. */
    static PatchSelection of(
            List<String> enable, List<String> disable,
            Map<String, Map<String, OptionValue>> options, boolean ignoreVersions) {
        return new PatchSelection(PatchPreset.NONE, enable, disable, options, ignoreVersions, null);
    }
}
