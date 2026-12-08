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

import app.reseam.sdk.ReseamAndroidHost;
import app.reseam.sdk.ReseamSdkKt;

/**
 * Command-line entry point. EnhanciPy talks to it only through arguments,
 * JSON on stdout and the exit codes below; nothing of the SDK crosses that line.
 *
 * Commands: health. (inspect and patch follow in later changes.)
 */
public final class Main {
    /** Exit codes. Keep in step with LauncherExit in src/reseam_runtime.py. */
    static final int OK = 0;
    static final int PATCH_FAILED = 1;
    static final int USAGE = 2;
    static final int UNTRUSTED_OR_ENGINE_MISMATCH = 3;
    static final int ENGINE_INIT_FAILED = 4;
    static final int DOWNLOAD_OR_IO_FAILED = 5;

    /** SHA-256 of the bytes 01 02 03, as the engine's fingerprint function prints it. */
    private static final String SELF_TEST_FINGERPRINT =
            "03:90:58:C6:F2:C0:CB:49:2C:53:3B:0A:4D:14:EF:77:CC:0F:78:AB:CC:CE:D5:28:7D:84:A1:A2:01:1C:FB:81";

    private Main() {}

    public static void main(String[] args) {
        int code;
        if (args.length == 1 && args[0].equals("health")) {
            code = health();
        } else {
            System.out.println(json(false, "usage: Main health"));
            code = USAGE;
        }
        System.out.flush();
        System.exit(code);
    }

    /** Loads the engine and runs one native call whose answer is known in advance. */
    private static int health() {
        try {
            ReseamAndroidHost.setClassLoader(Main.class.getClassLoader());
            String fingerprint = ReseamSdkKt.certificateFingerprint(new byte[] {1, 2, 3});
            if (!SELF_TEST_FINGERPRINT.equals(fingerprint)) {
                System.out.println(json(false, "engine self-test returned an unexpected result: " + fingerprint));
                return ENGINE_INIT_FAILED;
            }
            System.out.println(json(true, "engine self-test passed"));
            return OK;
        } catch (Throwable t) {
            System.out.println(json(false, "engine failed to start: " + t));
            return ENGINE_INIT_FAILED;
        }
    }

    private static String json(boolean ok, String message) {
        return "{\"ok\":" + ok
                + ",\"launcher\":\"enhancipy-reseam\""
                + ",\"java\":" + quote(System.getProperty("java.version"))
                + ",\"message\":" + quote(message) + "}";
    }

    private static String quote(String s) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') {
                out.append('\\').append(c);
            } else if (c < 0x20) {
                out.append(String.format("\\u%04x", (int) c));
            } else {
                out.append(c);
            }
        }
        return out.append('"').toString();
    }
}
