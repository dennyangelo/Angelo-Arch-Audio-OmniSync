function angelo --description 'Audio output + music-reactive lights (angelo help)'
    # All logic lives in angelo.py next to this repo. Finds the repo via:
    #   1. $ANGELO_DIR  2. this file's symlink target (install.sh links it)  3. common clone paths
    set -l repo ""
    if set -q ANGELO_DIR; and test -f "$ANGELO_DIR/angelo.py"
        set repo $ANGELO_DIR
    else
        set -l fn_file (functions --details angelo)
        if test -f "$fn_file"
            set -l resolved (path dirname (path dirname (path resolve $fn_file)))
            test -f "$resolved/angelo.py"; and set repo $resolved
        end
    end
    if test -z "$repo"
        for candidate in ~/arch-poormans-audiosync-ambilight ~/govee-ledfx-sync
            if test -f "$candidate/angelo.py"
                set repo $candidate
                break
            end
        end
    end
    if test -z "$repo"
        echo "angelo: can't find the repo (angelo.py)." >&2
        echo "  Fix: set -Ux ANGELO_DIR /path/to/arch-poormans-audiosync-ambilight   (or re-run ./install.sh)" >&2
        return 1
    end
    python3 "$repo/angelo.py" $argv
end
