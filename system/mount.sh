#!/system/bin/sh

PKG_NAME="$1"
APP_NAME="$2"
APP_VER="$3"
SOURCE="$4"
# Absolute workspace + patched APK are passed by Python: `su` does not start in
# the workspace, so relative "apps/..." paths cannot be opened.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKSPACE="${5:-$SCRIPT_DIR/..}"
PATCHED_SRC="${6:-$WORKSPACE/apps/$APP_NAME/$APP_VER-$SOURCE.apk}"
STOCK_SRC="$WORKSPACE/apps/$APP_NAME/$APP_VER"
# Optional: exact stock APK that was patched (e.g. a file imported from outside the workspace).
STOCK_OVERRIDE="$7"

log() {
    echo "- $1" >> "/storage/emulated/0/Enhancify/mount_log.txt"
}

rm "/storage/emulated/0/Enhancify/mount_log.txt"

log "START"

for DIR in /data/local/tmp/enhancipy/ /data/adb/post-fs-data.d/ /data/adb/service.d/; do
    if [ ! -e $DIR ]; then
        mkdir "$DIR"
        log "$DIR created."
    fi
done

for FILE in "/data/adb/post-fs-data.d/umount_$PKG_NAME.sh" "/data/adb/service.d/mount_$PKG_NAME.sh" "/data/local/tmp/enhancipy/$PKG_NAME.apk"; do
    if [ -e "$FILE" ]; then
        rm "$FILE"
        log "$FILE deleted."
    fi
done

is_installed() {
    pm list packages 2>/dev/null | tr -d '\r' | grep -qx "package:$PKG_NAME"
}

# dumpsys can print versionName more than once (e.g. updated system apps);
# the first line is the active install.
installed_version() {
    dumpsys package "$PKG_NAME" 2>/dev/null | sed -n '/versionName/s/.*=//p' | head -n 1 | tr -d '\r '
}

log "Checking if $APP_NAME $APP_VER is installed"
if ! (is_installed && [ "$(installed_version)" = "$APP_VER" ]); then

    if is_installed; then
        log "$APP_NAME $APP_VER is NOT installed (found $(installed_version)) !!"
    else
        log "$APP_NAME $APP_VER is NOT installed !!"
    fi
    log "Installing $APP_NAME $APP_VER..."

    if [ -n "$STOCK_OVERRIDE" ] && [ -f "$STOCK_OVERRIDE" ]; then
        STOCK_KIND="file"
        STOCK_FILE="$STOCK_OVERRIDE"
    elif [ -d "$STOCK_SRC" ]; then
        STOCK_KIND="split"
    elif [ -f "$STOCK_SRC.apk" ]; then
        STOCK_KIND="file"
        STOCK_FILE="$STOCK_SRC.apk"
    else
        STOCK_KIND="none"
    fi

    case "$STOCK_KIND" in
    split)
        # Stage in /data/local/tmp: pm (system_server) may not read Termux paths.
        STAGE="/data/local/tmp/enhancipy/stock_$PKG_NAME"
        rm -rf "$STAGE"
        mkdir -p "$STAGE"
        cp -f "$STOCK_SRC"/* "$STAGE"/
        chmod -R a+rX "$STAGE"
        if pm install --user 0 -r "$STAGE"/*; then
            log "$APP_NAME $APP_VER [split] installed."
        else
            log "$APP_NAME $APP_VER [split] install failed !!"
        fi
        rm -rf "$STAGE"
        ;;
    file)
        STAGE="/data/local/tmp/enhancipy/stock_$PKG_NAME.apk"
        cp -f "$STOCK_FILE" "$STAGE"
        chmod 644 "$STAGE"
        if pm install --user 0 -r "$STAGE"; then
            log "$APP_NAME $APP_VER installed."
        else
            log "$APP_NAME $APP_VER install failed !!"
        fi
        rm -f "$STAGE"
        ;;
    *)
        log "Stock APK for $APP_NAME $APP_VER not found in the workspace."
        ;;
    esac

    if is_installed; then
        log "Using installed $APP_NAME $(installed_version) as the mount base."
    fi
fi

if ! is_installed; then
    log "$APP_NAME $APP_VER installation failed !!"
    log "Exit !!"
    exit 1
fi

STOCK_APP_PATH=$(pm path "$PKG_NAME" | sed -n "/base/s/package://p")
PATCHED_APP_PATH="/data/local/tmp/enhancipy/$PKG_NAME.apk"

log "Force stopping..."
am force-stop "$PKG_NAME"

log "Unmounting previous mounts..."
grep "$PKG_NAME" /proc/mounts | cut -d " " -f 2 | sed "s/apk.*/apk/" | xargs -r umount -l

log "Copying apk to $PATCHED_APP_PATH..."
cp -f "$PATCHED_SRC" "$PATCHED_APP_PATH"
if [ ! -e "$PATCHED_APP_PATH" ]; then
    log "Path: $PATCHED_APP_PATH does not exist !!"
    log "Exit !!"
    exit 1
fi

log "Setting up permissions..."
chmod 644 "$PATCHED_APP_PATH"
chown system:system "$PATCHED_APP_PATH"
chcon u:object_r:apk_data_file:s0 "$PATCHED_APP_PATH"

log "Mounting app..."
mount -o bind "$PATCHED_APP_PATH" "$STOCK_APP_PATH"

if ! grep -q "$PKG_NAME" /proc/mounts; then
    log "Mount failed !!"
    log "Exit !!"
    exit 1
fi

log "Force stopping..."
am force-stop "$PKG_NAME"

log "Clearing cache..."
pm clear --cache-only "$PKG_NAME"

log "Creating boot scripts..."
cat << EOF > "/data/adb/service.d/mount_$PKG_NAME.sh"
#!/system/bin/sh
while [ "\$(getprop sys.boot_completed | tr -d '\r')" != "1" ]; do sleep 5; done

BASE_PATH="$PATCHED_APP_PATH"
STOCK_PATH="\$(pm path $PKG_NAME | sed -n '/base/s/package://p')"
am force-stop "$PKG_NAME"
chcon u:object_r:apk_data_file:s0 "\$BASE_PATH"
[ ! -z "\$STOCK_PATH" ] && mount -o bind "\$BASE_PATH" "\$STOCK_PATH"
am force-stop "$PKG_NAME"
EOF

cat << EOF > "/data/adb/post-fs-data.d/umount_$PKG_NAME.sh"
#!/system/bin/sh
STOCK_PATH="\$(pm path "$PKG_NAME" | sed -n '/base/s/package://p')"
[ ! -z "\$STOCK_PATH" ] && umount -l "\$STOCK_PATH"
grep "$PKG_NAME" /proc/mounts | cut -d " " -f 2 | sed "s/apk.*/apk/" | xargs -r umount -l
EOF

chmod 0755 "/data/adb/service.d/mount_$PKG_NAME.sh"
chmod 0755 "/data/adb/post-fs-data.d/umount_$PKG_NAME.sh"

log "Install Successful."
log "End."

exit 0
