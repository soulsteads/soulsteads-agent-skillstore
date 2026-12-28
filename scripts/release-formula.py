#!/usr/bin/env python3
"""Write the channel-specific Homebrew formula from verified asset checksums."""
import argparse
import re
from pathlib import Path

PLATFORMS = {
    "macos-arm64": ("on_macos", "on_arm"),
    "macos-x86_64": ("on_macos", "on_intel"),
    "linux-arm64": ("on_linux", "on_arm"),
    "linux-amd64": ("on_linux", "on_intel"),
}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("stable", "rust", "native"))
    parser.add_argument("version")
    parser.add_argument("assets", type=Path)
    args = parser.parse_args()
    stable = args.channel == "stable"
    preview = args.channel == "rust"
    suffix = "" if stable else r"(?:-beta\.[0-9]+)?"
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+" + suffix, args.version)
    name = "soulsteads-agent-skillstore" + ("-rust" if preview else "")
    klass = "SoulsteadsAgentSkillstore" + ("Rust" if preview else "")
    tag = ("rust-v" if preview else "v") + args.version
    checksums = {}
    for line in (args.assets / "SHA256SUMS").read_text().splitlines():
        digest, filename = line.split()
        assert re.fullmatch(r"[0-9a-f]{64}", digest) and filename not in checksums
        checksums[filename] = digest
    repo = "https://github.com/soulsteads/soulsteads-agent-skillstore"
    text = []
    if not stable:
        text += [
            'require "open3"',
            '',
            'class SkillstoreGlibcRequirement < Requirement',
            '  fatal true',
            '  satisfy(build_env: false) do',
            '    begin',
            '      output, status = Open3.capture2({"LC_ALL" => "C"}, "/usr/bin/getconf", "GNU_LIBC_VERSION")',
            r'      match = /\Aglibc ([0-9]{1,4})\.([0-9]{1,4})(?:\.[0-9]{1,4})?\n?\z/.match(output)',
            '      status.success? && match && ([match[1].to_i, match[2].to_i] <=> [2, 39]) >= 0',
            '    rescue SystemCallError',
            '      false',
            '    end',
            '  end',
            '  def message',
            '    "Native Skillstore on Linux requires glibc 2.39 or later."',
            '  end',
            'end',
            '',
        ]
    text += [
        f"class {klass} < Formula",
        '  desc "Soulsteads Agent Skillstore' + (" native preview" if preview else "") + '"',
        f'  homepage "{repo}"', f'  version "{args.version}"', '  license "Apache-2.0"',
    ]
    if stable:
        text.append('  depends_on "python@3.12"')
    if not stable:
        text += ['  on_linux do', '    depends_on SkillstoreGlibcRequirement', '  end']
    for platform, (os, cpu) in PLATFORMS.items():
        asset = f"{name}-{args.version}-{platform}.tar.gz"
        text += [f"  {os} do", f"    {cpu} do", f'      url "{repo}/releases/download/{tag}/{asset}"',
                 f'      sha256 "{checksums[asset]}"', "    end", "  end"]
    text += ["  def install", '    doc.install "LICENSE", "NOTICE"']
    if stable:
        text += ['    ENV["PYTHON"] = Formula["python@3.12"].opt_bin/"python3.12"',
                 '    libexec.mkpath', '    system "bash", "install.sh", libexec/"stable"',
                 '    bin.install_symlink libexec/"stable/bin/soulsteads-skillstore"',
                 '    bin.install_symlink libexec/"stable/bin/skillstore"']
    else:
        text += ['    libexec.install "bin", "plugins", "integrations"',
                 '    doc.install "third-party"']
        command = "soulsteads-skillstore-rust" if preview else "soulsteads-skillstore"
        text.append(f'    bin.install_symlink libexec/"bin/{command}"')
        if not preview:
            text.append('    bin.install_symlink libexec/"bin/skillstore"')
    command = "soulsteads-skillstore-rust" if preview else "soulsteads-skillstore"
    text += ["  end", "  test do", f'    system bin/"{command}", "--help"']
    if stable:
        text += [
            f'    assert_equal "soulsteads-skillstore {args.version}", shell_output("#{{bin}}/soulsteads-skillstore --version").strip',
            f'    assert_equal "soulsteads-skillstore {args.version}", shell_output("#{{bin}}/skillstore --version").strip',
            '    system libexec/"stable/bin/python", "-I", "-c",',
            '           "import pathlib, sys, yaml; assert pathlib.Path(yaml.__file__).resolve().is_relative_to(sys.prefix)"',
        ]
    if args.channel == "native":
        for alias in ("soulsteads-skillstore", "skillstore"):
            text.append(f'    assert_equal "skillstore-rust {args.version}", shell_output("#{{bin}}/{alias} --version").strip')
    text += ["  end", "end"]
    (args.assets / f"{name}.rb").write_text("\n".join(text) + "\n")

if __name__ == "__main__":
    main()
