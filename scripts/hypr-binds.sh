#!/usr/bin/env bash
# Manage the optional Hyprland fallback binds for Jarvis.
#
# By default Jarvis reads /dev/input directly so it can tell the two Shift keys
# apart. That is what makes "Copilot + Right Shift" work as the continuous
# conversation toggle, and it lets the external jarvis-hotkey.service reserve
# Copilot + Right Alt + Right Shift for starting/stopping the server. In that mode the
# Hyprland binds must be removed or the Copilot key would start push-to-talk twice.
#
#   scripts/hypr-binds.sh            remove the fallback binds (default)
#   scripts/hypr-binds.sh --install  install Hyprland-only push-to-talk binds
#   scripts/hypr-binds.sh --remove   remove the managed block
set -euo pipefail

KEYBINDS="${HYPR_KEYBINDS:-$HOME/.config/hypr/custom/keybinds.lua}"
BEGIN="-- >>> jarvis push-to-talk"
END="-- <<< jarvis push-to-talk"

if [[ ! -f "$KEYBINDS" ]]; then
  echo "No Lua keybinds file at: $KEYBINDS" >&2
  echo "For a classic hyprland.conf setup, add these lines instead:" >&2
  echo '  bind  = SUPER SHIFT, 201, exec, curl -s -X POST http://127.0.0.1:8765/api/ptt/start' >&2
  echo '  bindr = SUPER SHIFT, 201, exec, curl -s -X POST http://127.0.0.1:8765/api/ptt/stop' >&2
  exit 1
fi

# Remove any previous managed block so rerunning is idempotent.
sed -i "/^${BEGIN//\//\\/}/,/^${END//\//\\/}/d" "$KEYBINDS"

install_binds() {
cat >> "$KEYBINDS" <<'EOF'

-- >>> jarvis push-to-talk (managed by ~/jarvis/scripts/hypr-binds.sh) >>>
-- Fallback only: the backend's evdev listener normally owns the Copilot key
-- so it can distinguish Right Shift for the continuous-conversation toggle.
-- The Copilot key is Super+Shift+F23 (keycode 201).
local jarvisPttStart = "curl -s -X POST http://127.0.0.1:8765/api/ptt/start"
local jarvisPttStop = "curl -s -X POST http://127.0.0.1:8765/api/ptt/stop"
for _, mods in ipairs({ "SUPER + SHIFT", "SUPER" }) do
    hl.bind(mods .. " + code:201", hl.dsp.exec_cmd(jarvisPttStart), { description = "Jarvis: Push-to-talk" })
    hl.bind(mods .. " + code:201", hl.dsp.exec_cmd(jarvisPttStop), { release = true })
end
-- <<< jarvis push-to-talk <<<
EOF
}

case "${1:-}" in
  --install)
    install_binds
    hyprctl reload >/dev/null
    echo "Installed Hyprland push-to-talk binds."
    echo "Stop the backend hotkey listener (or set [hotkeys] enabled = false) to avoid double triggers."
    ;;
  --remove|"")
    hyprctl reload >/dev/null
    echo "Removed Jarvis Hyprland binds. The backend now owns the Copilot key."
    ;;
  *)
    echo "Usage: $0 [--install|--remove]" >&2
    exit 2
    ;;
esac
