"""Connection snippets for MCP clients, with paths of this installation (the folder can be copied anywhere).

`kb.py mcp-config` prints them; `kb.py mcp-config --install <name or menu number>` merges the server into that client's
own config file, `--install-file PATH` into any other app's JSON file, after saving a backup next to it. Nothing is
installed without the explicit flag. Adding an app = one row of CLIENTS.
"""

import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import config

NAME = "biomedical-kb"


def server_command(tools=None, memory=False):
    """`tools="brainstorm"` limits the server to the brainstorm toolset; `memory` switches AN-20 memory on (never for a
    client that may only retrieve, e.g. Hermes or the generic snippet)."""
    venv = config.ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = venv if venv.is_file() else Path(sys.executable)
    flags = (["--tools", tools] if tools and tools != "all" else []) + (["--memory"] if memory else [])
    return str(python), [str(config.ROOT / "scripts" / "kb.py"), "mcp", *flags]


def _json_entry(tools=None, memory=False):
    command, args = server_command(tools, memory)
    return {"command": command, "args": args, "env": {"PYTHONUTF8": "1"}}


def _claude_desktop_dir(home):
    """Windows: the folder the installed app really reads. Newer builds keep it in %LOCALAPPDATA%\\Claude-Data\\claude_<id>
    (leaving only a `.user-data-left.*` marker in %APPDATA%\\Claude), older Store builds in their redirected AppData."""
    if os.name != "nt":
        return home / "Library" / "Application Support" / "Claude"
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    found = sorted(p.parent for p in local.glob("Claude-Data/claude_*/config.json"))
    found += sorted(p for p in local.glob("Packages/Claude_*/LocalCache/Roaming/Claude") if not any(p.glob(".user-data-left.*")))
    return found[0] if found else Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "Claude"


# One row per AI app, in printed order; the rows with a file are the --install menu, numbered from 1.
# (name, label, config file: home -> Path or None = set up by the printed command, server key, memory)
# A `.toml` file gets a `[key.biomedical-kb]` section, any other file a JSON `{key: {...}}`. memory = AN-20: only an app
# that may keep the researcher's memory (CONTRACTS §10); every other row and --install-file never get `--memory`.
CLIENTS = (
    ("claude-desktop", "Claude Desktop", lambda home: _claude_desktop_dir(home) / "claude_desktop_config.json",
     "mcpServers", True),
    ("claude-code", "Claude Code", None, None, False),
    ("codex", "Codex", lambda home: Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml",
     "mcp_servers", True),
    ("gemini-cli", "Gemini CLI", lambda home: home / ".gemini" / "settings.json", "mcpServers", False),
    ("cursor", "Cursor", lambda home: home / ".cursor" / "mcp.json", "mcpServers", False),
)


def config_paths():
    home = Path.home()
    return {name: file(home) for name, _, file, _, _ in CLIENTS if file}


def _menu():
    return list(enumerate((row for row in CLIENTS if row[2]), 1))


def menu_line():
    return "   ".join(f"{n} = {row[1]}" for n, row in _menu())


def _toml(key, tools, memory):
    # ensure_ascii=False: a "😀" surrogate pair (e.g. an emoji in the folder name) is not valid TOML
    q = lambda s: json.dumps(s, ensure_ascii=False)
    command, args = server_command(tools, memory)
    return f'[{key}.{NAME}]\ncommand = {q(command)}\nargs = [{", ".join(map(q, args))}]\nenv = {{ PYTHONUTF8 = "1" }}\n'


def snippets(tools=None):
    command, args = server_command(tools)
    paths = config_paths()
    out = {}
    for name, _, file, key, memory in CLIENTS:
        if not file:   # claude-code; user scope = every folder, not only the one where the command was run
            quoted = " ".join(f'"{a}"' for a in [command, *args])
            out[name] = {"run": f"claude mcp add --scope user {NAME} -e PYTHONUTF8=1 -- {quoted}"}
        elif paths[name].suffix == ".toml":
            out[name] = {"file": str(paths[name]), "add": _toml(key, tools, memory)}
        else:
            out[name] = {"file": str(paths[name]), "add": {key: {NAME: _json_entry(tools, memory)}}}
    out["generic"] = {"transport": "stdio", "command": command, "args": args, "env": {"PYTHONUTF8": "1"}}
    return out


def _backup(path):
    """One `.bak` beside the file, replaced on each install (re-running never piles up copies)."""
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, backup)
        return str(backup)
    return None


def _merge_json(path, key, entry):
    data = {}
    if path.exists():
        try:  # utf-8-sig: Notepad may have saved the file with a BOM
            data = json.loads(path.read_text(encoding="utf-8-sig").strip() or "{}")
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError(f"{path} không phải JSON hợp lệ ({e}); sửa hoặc đổi tên file đó rồi chạy lại. "
                             "Không thay đổi gì.") from None
        if not isinstance(data, dict) or not isinstance(data.get(key, {}), dict):
            raise ValueError(f"{path}: cấu trúc lạ (cần {{\"{key}\": {{...}}}}); không thay đổi gì.")
    if data.get(key, {}).get(NAME) == entry:
        return {"file": str(path), "note": "unchanged"}
    backup = _backup(path)
    data.setdefault(key, {})[NAME] = entry   # same key: a moved folder replaces the old path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return {"file": str(path), "backup": backup}


def _merge_toml(path, key, add):
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""   # a BOM must not hide the first header
    # drop this server's old section (and its sub-tables) so a moved folder replaces the old path
    # (a header may carry a comment or end the file; comment lines just above the next header stay)
    # (the header may also be indented or quote the name: a second table of the same name makes Codex refuse the file)
    rest = re.sub(rf"(?ms)^[ \t]*\[{re.escape(key)}\.[\"']?{re.escape(NAME)}[\"']?(?:\.[^\]\n]*)?\][^\n]*(?:\n|\Z).*?"
                  rf"(?=^(?:[ \t]*(?:#[^\n]*)?\n)*[ \t]*\[|\Z)", "", text).strip()
    new = rest + ("\n\n" if rest else "") + add
    if new == text:
        return {"file": str(path), "note": "unchanged"}
    backup = _backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8", newline="\n")
    return {"file": str(path), "backup": backup}


def _row(client):
    """A menu number, name or label of the --install menu -> that app's CLIENTS row."""
    choice = str(client).strip().lower()
    for number, row in _menu():
        if choice in (str(number), row[0], row[1].lower()):
            return row
    raise ValueError(f"không có {client!r} trong danh sách ({menu_line()}); Claude Code: chạy lệnh đã in; "
                     "ứng dụng khác: --install-file <file JSON>. Không thay đổi gì.")


def install(client, tools=None):
    """Merge this server into one listed app's config file (backup first). Returns a short report."""
    name, _, _, key, memory = _row(client)
    path = config_paths()[name]
    if path.suffix == ".toml":
        return {"client": name, **_merge_toml(path, key, _toml(key, tools, memory))}
    return {"client": name, **_merge_json(path, key, _json_entry(tools, memory))}


def install_file(path, tools=None):
    """Any other app whose JSON config holds {"mcpServers": {...}}: the same merge, never `--memory` (AN-20). The file
    may be new, its folder must exist (a mistyped folder is refused, not created)."""
    path = Path(path).expanduser()
    if path.is_dir() or not path.parent.is_dir():
        raise ValueError(f"{path}: cần đường dẫn tới một file JSON trong thư mục có sẵn; không thay đổi gì.")
    return {"client": "file", **_merge_json(path, "mcpServers", _json_entry(tools))}


def report_text(tools=None):
    lines = ["Kết nối kho tri thức với ứng dụng AI qua MCP (chạy trên máy, không mở cổng mạng).",
             "Ứng dụng AI tự bật `kb.py mcp` khi cần. Sau khi thêm, khởi động lại ứng dụng đó.", ""]
    for client, item in snippets(tools).items():
        lines.append(f"== {client}")
        if "file" in item:
            lines.append(f"   File: {item['file']}")
        if "run" in item:
            lines.append(f"   Chạy lệnh: {item['run']}")
            lines.append(f"   (đã thêm trước đó, hoặc thư mục đã chuyển chỗ: chạy trước claude mcp remove --scope user {NAME})")
        if "add" in item:
            add = item["add"] if isinstance(item["add"], str) else json.dumps(item["add"], ensure_ascii=False, indent=2)
            lines.append("   Thêm:\n" + "\n".join("     " + x for x in add.splitlines()))
        if client == "generic":
            lines.append("   (Hermes hoặc ứng dụng khác: stdio) " + json.dumps(item, ensure_ascii=False))
            lines.append("   Hermes dùng mô hình đám mây (vd. qua 9router): mỗi câu hỏi gửi trích dẫn và hình từ kho tới nhà cung "
                         "cấp đó, không rõ là ai; chỉ dùng để hỏi đáp, không dùng cho phân tích bài hàng loạt.")   # O1/Q6
        lines.append("")
    lines += ["Tự thêm vào file cấu hình (có sao lưu .bak): kb.py mcp-config --install <số hoặc tên>",
              "   " + menu_line(),
              'Ứng dụng khác có file cấu hình JSON dạng {"mcpServers": {...}}: kb.py mcp-config --install-file "<đường dẫn file>"',
              "   (file dạng khác: chép phần generic ở trên vào cài đặt MCP của ứng dụng đó)",
              "Chỉ ứng dụng AI cài trên máy này nối được; trang web AI (chat trên trình duyệt) không nối được."]
    return "\n".join(lines)


def menu(ask=input):
    """The questions of `2 - Ket noi AI (MCP).bat`, asked here so cmd never parses typed text (a dragged path may hold
    accents, spaces, & ( ) % or quotes). Returns the install report, or None when nothing is added."""
    print("Bạn dùng AI để làm gì?\n  1 = chỉ hỏi đáp (17 công cụ, tốn ít token hơn)   2 = cả phân tích bài mới (đủ 55 công cụ)")
    tools = "brainstorm" if ask("Chọn (bỏ trống = 2): ").strip() == "1" else "all"
    print(report_text(tools) + "\n\nMuốn tự thêm vào ứng dụng AI: gõ SỐ hoặc TÊN trong danh sách trên rồi Enter.\n"
          "  k = ứng dụng khác có file cấu hình JSON   bỏ trống = không thêm gì")
    choice = ask("Chọn: ").strip().strip('"')
    if choice.lower() == "k":
        path = ask("Đường dẫn file cấu hình JSON của ứng dụng đó (kéo thả file vào đây): ").strip().strip('"')
        return install_file(path, tools) if path else None
    return install(choice, tools) if choice else None
