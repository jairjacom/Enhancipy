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
package dalvik.system;

import java.io.File;
import java.net.URL;
import java.net.URLClassLoader;
import java.util.ArrayList;
import java.util.List;

/**
 * The SDK's Android build asks its host for a DexClassLoader to load patch
 * jars. On a desktop JVM there is none, so this stand-in loads the same jars
 * through a plain URLClassLoader.
 */
public class DexClassLoader extends URLClassLoader {
    public DexClassLoader(String dexPath, String optimizedDirectory, String librarySearchPath, ClassLoader parent)
            throws Exception {
        super(urls(dexPath), parent);
    }

    private static URL[] urls(String dexPath) throws Exception {
        List<URL> urls = new ArrayList<>();
        for (String path : dexPath.split(":")) {
            if (!path.isEmpty()) {
                urls.add(new File(path).toURI().toURL());
            }
        }
        return urls.toArray(new URL[0]);
    }
}
