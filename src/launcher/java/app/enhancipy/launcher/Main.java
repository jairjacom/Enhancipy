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

import app.reseam.sdk.AppIdentity;
import app.reseam.sdk.BundleMetadata;
import app.reseam.sdk.Incompatibility;
import app.reseam.sdk.InspectRequest;
import app.reseam.sdk.InspectResponse;
import app.reseam.sdk.OptionDeclaration;
import app.reseam.sdk.OptionValue;
import app.reseam.sdk.PatchMetadata;
import app.reseam.sdk.PatchSpec;
import app.reseam.sdk.Abi;
import app.reseam.sdk.InstallMethod;
import app.reseam.sdk.LogLevel;
import app.reseam.sdk.PatchOutcome;
import app.reseam.sdk.PatchOutput;
import app.reseam.sdk.PatchPreset;
import app.reseam.sdk.PatchRef;
import app.reseam.sdk.PatchRequest;
import app.reseam.sdk.PatchResult;
import app.reseam.sdk.PatchSelection;
import app.reseam.sdk.PatchStatus;
import app.reseam.sdk.Problem;
import app.reseam.sdk.ReseamAndroidHost;
import app.reseam.sdk.ReseamSdkKt;
import app.reseam.sdk.RunEvent;
import app.reseam.sdk.SdkError;
import app.reseam.sdk.SigningIdentity;
import app.reseam.sdk.Trust;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;

/**
 * Command-line entry point. EnhanciPy talks to it only through arguments,
 * JSON on stdout and the exit codes below; nothing of the SDK crosses that line.
 *
 * <pre>
 * health
 * inspect --apk FILE --bundle FILE --trust KEY --abi ABI
 * patch   --apk FILE --bundle FILE --trust KEY --abi ABI --out FILE
 *         --signing-p12 FILE --signing-password PW
 *         --enable ID [--enable ID]... [--disable ID]...
 *         [--option ID KEY VALUE]...
 *         [--ignore-versions] [--leave-out-failed]
 * </pre>
 *
 * Every line on stdout is one JSON object. {@code patch} streams
 * {@code {"event":...}} lines (phase, patch_started, patch_finished, log, info)
 * and ends with {@code {"event":"result","ok":...}}.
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

    /** A command-line mistake; reported with exit code USAGE. */
    private static final class UsageException extends Exception {
        UsageException(String message) {
            super(message);
        }
    }

    /** An option value the bundle rejects; reported with exit code USAGE and flagged so EnhanciPy shows the text as is. */
    private static final class InvalidOptionException extends Exception {
        InvalidOptionException(String message) {
            super(message);
        }
    }

    public static void main(String[] args) {
        int code;
        try {
            if (args.length == 0) {
                throw new UsageException("usage: Main health | inspect ... | patch ...");
            }
            Args parsed = Args.parse(args, 1);
            switch (args[0]) {
                case "health":
                    code = health();
                    break;
                case "inspect":
                    code = guarded(() -> inspect(parsed));
                    break;
                case "patch":
                    code = guarded(() -> patch(parsed));
                    break;
                default:
                    throw new UsageException("unknown command: " + args[0]);
            }
        } catch (UsageException e) {
            System.out.println(json(false, e.getMessage()));
            code = USAGE;
        }
        System.out.flush();
        System.exit(code);
    }

    private interface Command {
        int run() throws Exception;
    }

    /** Runs a command and turns every failure into one JSON line plus the matching exit code. */
    private static int guarded(Command command) {
        try {
            ReseamAndroidHost.setClassLoader(Main.class.getClassLoader());
        } catch (Throwable t) {
            System.out.println(result(false, "engine failed to start: " + t, List.of()));
            return ENGINE_INIT_FAILED;
        }
        try {
            return command.run();
        } catch (InvalidOptionException e) {
            System.out.println(result(false, e.getMessage(), List.of(), true));
            return USAGE;
        } catch (UsageException e) {
            System.out.println(result(false, e.getMessage(), List.of()));
            return USAGE;
        } catch (SdkError e) {
            Problem problem = e.getProblem();
            List<String> failed = new ArrayList<>();
            if (problem instanceof Problem.PatchesFailed) {
                for (PatchRef ref : ((Problem.PatchesFailed) problem).getPatches()) {
                    failed.add(ref.getId());
                }
            }
            System.out.println(result(false, String.valueOf(e.getMessage()), failed));
            return exitFor(problem);
        } catch (OutOfMemoryError e) {
            System.out.println(result(false, "OutOfMemoryError: the patcher ran out of memory", List.of()));
            return PATCH_FAILED;
        } catch (LinkageError e) {
            // The engine's own classes or native library are broken (a missing class or method,
            // a failed static initialiser): the engine failed, not the patch or the bundle.
            System.out.println(result(false, "engine failed: " + e, List.of()));
            e.printStackTrace();
            return ENGINE_INIT_FAILED;
        } catch (Throwable t) {
            System.out.println(result(false, "unexpected failure: " + t, List.of()));
            t.printStackTrace();
            return PATCH_FAILED;
        }
    }

    private static int exitFor(Problem problem) {
        if (problem instanceof Problem.UntrustedBundle
                || problem instanceof Problem.EngineTooOld
                || problem instanceof Problem.BundleTooOld) {
            return UNTRUSTED_OR_ENGINE_MISMATCH;
        }
        if (problem instanceof Problem.UnreadableApk || problem instanceof Problem.UnreadableBundle) {
            return DOWNLOAD_OR_IO_FAILED;
        }
        if (problem instanceof Problem.UnknownAbi
                || problem instanceof Problem.UnknownPreset
                || problem instanceof Problem.SingleFileComponents) {
            return USAGE;
        }
        return PATCH_FAILED;
    }

    // ------------------------------------------------------------------ health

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

    // ------------------------------------------------------------------- patch

    private static int patch(Args args) throws Exception {
        String apk = args.required("apk");
        String bundle = args.required("bundle");
        String outFile = args.required("out");
        Abi abi = abi(args.required("abi"));
        Trust trust = new Trust(args.all("trust"));
        SigningIdentity signing = new SigningIdentity.Pkcs12(
                args.required("signing-p12"), args.required("signing-password"));

        // Only the ids EnhanciPy sends are enabled; the bundle's own presets are not used.
        PatchSelection selection = new PatchSelection(
                PatchPreset.NONE, args.all("enable"), args.all("disable"),
                options(args, apk, bundle, abi, trust), args.flag("ignore-versions"));

        PatchRequest request = new PatchRequest(
                apk, List.of(), List.of(bundle), trust, selection, new PatchOutput.SingleFile(outFile),
                List.of(abi), signing, false, InstallMethod.INSTALL, args.flag("leave-out-failed"), false);

        PatchOutcome outcome = ReseamSdkKt.patch(request, Main::emit);

        List<String> failed = new ArrayList<>();
        int applied = 0;
        for (PatchResult r : outcome.getResults()) {
            if (r.getStatus() instanceof PatchStatus.Applied) {
                applied++;
            } else if (r.getStatus() instanceof PatchStatus.Failed) {
                failed.add(r.getPatch().getId());
            }
        }
        System.out.println(result(true, applied + " patches applied", failed));
        return OK;
    }

    /** One event line per SDK event. Debug and info chatter is dropped: it is megabytes on a big app. */
    private static void emit(RunEvent event) {
        String line = null;
        if (event instanceof RunEvent.PhaseStarted) {
            line = "{\"event\":\"phase\",\"phase\":" + quote(((RunEvent.PhaseStarted) event).getPhase().name()) + "}";
        } else if (event instanceof RunEvent.PatchStarted) {
            line = "{\"event\":\"patch_started\",\"id\":" + quote(((RunEvent.PatchStarted) event).getPatch().getId()) + "}";
        } else if (event instanceof RunEvent.PatchFinished) {
            RunEvent.PatchFinished finished = (RunEvent.PatchFinished) event;
            PatchStatus status = finished.getStatus();
            String name = "applied";
            String reason = "";
            if (status instanceof PatchStatus.Failed) {
                name = "failed";
                reason = ((PatchStatus.Failed) status).getReason();
            } else if (status instanceof PatchStatus.Skipped) {
                name = "skipped";
                reason = ((PatchStatus.Skipped) status).getReason();
            }
            line = "{\"event\":\"patch_finished\",\"id\":" + quote(finished.getPatch().getId())
                    + ",\"status\":" + quote(name) + ",\"reason\":" + quote(reason) + "}";
        } else if (event instanceof RunEvent.PatchLog) {
            app.reseam.sdk.LogEntry entry = ((RunEvent.PatchLog) event).getField0();
            if (entry.getLevel() == LogLevel.WARN) {
                line = "{\"event\":\"log\",\"level\":\"WARN\",\"id\":" + quote(entry.getPatch().getId())
                        + ",\"message\":" + quote(entry.getMessage()) + "}";
            }
        } else if (event instanceof RunEvent.Info) {
            line = "{\"event\":\"info\",\"message\":" + quote(((RunEvent.Info) event).getMessage()) + "}";
        }
        if (line != null) {
            System.out.println(line);
            System.out.flush();
        }
    }

    private static Abi abi(String name) throws UsageException {
        Abi abi = ReseamSdkKt.abiNamed(name);
        if (abi == null) {
            throw new UsageException("unknown ABI: " + name);
        }
        return abi;
    }

    // ----------------------------------------------------------------- inspect

    private static InspectResponse inspectBundle(String apk, String bundle, Abi abi, Trust trust) {
        return ReseamSdkKt.inspect(new InspectRequest(apk, List.of(), List.of(bundle), List.of(abi), trust));
    }

    /**
     * One {"event":"inspect"} line: the app and every patch of the bundle with its id, texts,
     * default, dependencies, compatibility and typed options.
     */
    private static int inspect(Args args) throws Exception {
        InspectResponse response = inspectBundle(
                args.required("apk"), args.required("bundle"), abi(args.required("abi")), new Trust(args.all("trust")));
        for (BundleMetadata bundle : response.getBundles()) {
            if (!bundle.getTrusted()) {
                System.out.println(result(false, "The bundle's signer is not trusted: " + bundle.getPublicKey(), List.of()));
                return UNTRUSTED_OR_ENGINE_MISMATCH;
            }
            if (bundle.getProblem() != null) {
                System.out.println(result(false, String.valueOf(bundle.getProblem()), List.of()));
                return exitFor(bundle.getProblem());
            }
        }
        AppIdentity app = response.getApk().getIdentity();
        StringBuilder out = new StringBuilder("{\"event\":\"inspect\",\"ok\":true")
                .append(",\"package\":").append(quote(text(app.getPackageName())))
                .append(",\"version\":").append(quote(text(app.getVersionName())))
                .append(",\"patches\":[");
        boolean firstPatch = true;
        for (PatchMetadata meta : response.getPatches()) {
            PatchSpec spec = meta.getSpec();
            Incompatibility inc = meta.getIncompatibility();
            String incompatible = "";
            List<String> supported = List.of();
            if (inc instanceof Incompatibility.Version) {
                incompatible = "version";
                supported = ((Incompatibility.Version) inc).getExpectedNames();
            } else if (inc != null) {
                incompatible = "package";
            }
            List<String> dependencies = new ArrayList<>();
            for (PatchRef ref : spec.getDependencies()) {
                dependencies.add(ref.getId());
            }
            out.append(firstPatch ? "" : ",")
                    .append("{\"id\":").append(quote(spec.getId()))
                    .append(",\"name\":").append(quote(spec.getName()))
                    .append(",\"description\":").append(quote(text(spec.getDescription())))
                    .append(",\"default\":").append(spec.getEnabledByDefault())
                    .append(",\"hidden\":").append(spec.getHidden())
                    .append(",\"incompatible\":").append(quote(incompatible))
                    .append(",\"supported_versions\":").append(array(supported))
                    .append(",\"dependencies\":").append(array(dependencies))
                    .append(",\"options\":[");
            firstPatch = false;
            boolean firstOption = true;
            for (OptionDeclaration d : spec.getOptions()) {
                OptionValue def = d.getDefaultValue();
                out.append(firstOption ? "" : ",")
                        .append("{\"key\":").append(quote(d.getKey()))
                        .append(",\"title\":").append(quote(text(d.getTitle())))
                        .append(",\"description\":").append(quote(text(d.getDescription())))
                        .append(",\"type\":").append(quote(d.getOptionType().name().toLowerCase(java.util.Locale.ROOT)))
                        .append(",\"default\":").append(def == null ? "null" : quote(ReseamSdkKt.optionText(def)))
                        .append(",\"required\":").append(d.getRequired())
                        .append(",\"values\":").append(array(d.getValidValues()))
                        .append(",\"allows_custom\":").append(d.getAllowsCustom())
                        .append("}");
                firstOption = false;
            }
            out.append("]}");
        }
        System.out.println(out.append("]}"));
        return OK;
    }

    /** The typed values for every {@code --option ID KEY VALUE}, parsed by the bundle's own declaration. */
    private static java.util.Map<String, java.util.Map<String, OptionValue>> options(
            Args args, String apk, String bundle, Abi abi, Trust trust) throws Exception {
        java.util.Map<String, java.util.Map<String, OptionValue>> parsed = new HashMap<>();
        List<String> given = args.all("option");
        if (given.isEmpty()) {
            return parsed;
        }
        java.util.Map<String, PatchSpec> specs = new HashMap<>();
        for (PatchMetadata meta : inspectBundle(apk, bundle, abi, trust).getPatches()) {
            specs.put(meta.getSpec().getId(), meta.getSpec());
        }
        for (String triple : given) {
            String[] part = triple.split("\u001f", 3);
            PatchSpec spec = specs.get(part[0]);
            if (spec == null) {
                throw new InvalidOptionException("An option was given for a patch this bundle does not have: " + part[0]);
            }
            OptionDeclaration declaration = null;
            for (OptionDeclaration d : spec.getOptions()) {
                if (d.getKey().equals(part[1])) {
                    declaration = d;
                }
            }
            if (declaration == null) {
                throw new InvalidOptionException("The patch '" + spec.getName() + "' has no option '" + part[1] + "'.");
            }
            try {
                parsed.computeIfAbsent(part[0], k -> new HashMap<>()).put(part[1], ReseamSdkKt.parseOption(declaration, part[2]));
            } catch (Exception e) {
                throw new InvalidOptionException(
                        "The option '" + declaration.getTitle() + "' of the patch '" + spec.getName()
                                + "' does not accept \"" + part[2] + "\" (" + e.getClass().getSimpleName() + ").");
            }
        }
        return parsed;
    }

    private static String text(String s) {
        return s == null ? "" : s;
    }

    private static String array(List<String> items) {
        if (items == null) {
            return "[]";
        }
        StringBuilder out = new StringBuilder("[");
        for (int i = 0; i < items.size(); i++) {
            out.append(i == 0 ? "" : ",").append(quote(items.get(i)));
        }
        return out.append("]").toString();
    }

    // -------------------------------------------------------------------- json

    private static String result(boolean ok, String message, List<String> failed) {
        return result(ok, message, failed, false);
    }

    private static String result(boolean ok, String message, List<String> failed, boolean invalidOption) {
        StringBuilder out = new StringBuilder("{\"event\":\"result\",\"ok\":").append(ok)
                .append(",\"message\":").append(quote(message))
                .append(",\"invalid_option\":").append(invalidOption).append(",\"failed\":[");
        for (int i = 0; i < failed.size(); i++) {
            out.append(i == 0 ? "" : ",").append(quote(failed.get(i)));
        }
        return out.append("]}").toString();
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

    // -------------------------------------------------------------------- args

    /** {@code --name value} pairs (repeatable) and bare {@code --flag}s. */
    private static final class Args {
        private final java.util.Map<String, List<String>> values = new HashMap<>();

        static Args parse(String[] argv, int from) throws UsageException {
            Args parsed = new Args();
            for (int i = from; i < argv.length; i++) {
                if (!argv[i].startsWith("--")) {
                    throw new UsageException("unexpected argument: " + argv[i]);
                }
                String name = argv[i].substring(2);
                boolean isFlag = name.equals("ignore-versions") || name.equals("leave-out-failed");
                if (isFlag) {
                    parsed.values.computeIfAbsent(name, k -> new ArrayList<>()).add("true");
                } else if (name.equals("option")) {
                    if (i + 3 >= argv.length) {
                        throw new UsageException("--option needs a patch id, a key and a value");
                    }
                    parsed.values.computeIfAbsent(name, k -> new ArrayList<>())
                            .add(argv[i + 1] + "\u001f" + argv[i + 2] + "\u001f" + argv[i + 3]);
                    i += 3;
                } else {
                    if (i + 1 >= argv.length) {
                        throw new UsageException("--" + name + " needs a value");
                    }
                    parsed.values.computeIfAbsent(name, k -> new ArrayList<>()).add(argv[++i]);
                }
            }
            return parsed;
        }

        List<String> all(String name) {
            return values.getOrDefault(name, List.of());
        }

        String required(String name) throws UsageException {
            List<String> list = all(name);
            if (list.isEmpty()) {
                throw new UsageException("missing --" + name);
            }
            return list.get(list.size() - 1);
        }

        boolean flag(String name) {
            return values.containsKey(name);
        }
    }
}
