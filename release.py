# -*- coding: utf-8 -*-
"""SmartWork 배포 도우미.

1) Linux/서버(GitHub Actions 자동 빌드 모드 — 기본):
    python3 release.py --bump --notes "바뀐 내용"
    → APP_VERSION 을 0.0.1 올리고, RELEASE_NOTES.md 갱신 → git commit/tag/push
    → GitHub Actions(windows-latest)가 설치파일 + version.json 빌드 및 릴리스 자동 배포

    이미 APP_VERSION 을 올려 둔 상태라면:
    python3 release.py --notes "바뀐 내용"

2) Windows 로컬 직접 빌드 모드:
    python release.py --local --notes "바뀐 내용"
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "AARONYU-dot/SmartWork-releases"
LATEST_INFO = f"https://github.com/{REPO}/releases/latest/download/version.json"
SOURCE = os.path.join(HERE, "smartwork_pyside6.py")
NOTES_FILE = os.path.join(HERE, "RELEASE_NOTES.md")
ISCC_CANDIDATES = [
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Inno Setup 6", "ISCC.exe"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Inno Setup 6", "ISCC.exe"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
]


def die(message):
    print(f"\n[중단] {message}")
    sys.exit(1)


def read_version():
    with open(SOURCE, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        die("smartwork_pyside6.py 에서 APP_VERSION 을 찾지 못했습니다.")
    version = m.group(1).strip()
    if not re.fullmatch(r"\d+(\.\d+){1,3}", version):
        die(f"APP_VERSION 은 1.4.4 처럼 숫자와 점으로만 써야 자동 업데이트가 비교할 수 있습니다. (지금 값: {version})")
    return version


def bump_patch_version(version):
    parts = [int(x) for x in version.split(".")]
    while len(parts) < 3:
        parts.append(0)
    parts[-1] += 1
    return ".".join(str(x) for x in parts)


def write_version(new_version):
    with open(SOURCE, encoding="utf-8") as f:
        text = f.read()
    updated, count = re.subn(
        r'^(APP_VERSION\s*=\s*")([^"]+)(")',
        rf'\g<1>{new_version}\g<3>',
        text,
        count=1,
        flags=re.M,
    )
    if count != 1:
        die("smartwork_pyside6.py 의 APP_VERSION 을 갱신하지 못했습니다.")
    with open(SOURCE, "w", encoding="utf-8") as f:
        f.write(updated)


def version_tuple(text):
    return tuple(int(n) for n in re.findall(r"\d+", text))


def published_version():
    """GitHub 에 지금 올라가 있는 최신 버전(없거나 못 읽으면 None)."""
    try:
        req = urllib.request.Request(LATEST_INFO + f"?t={int(time.time())}", headers={"User-Agent": "SmartWork-Release"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8-sig"))
    except Exception:
        return None


def run(cmd, **kw):
    print("  >", " ".join(f'"{c}"' if " " in c else c for c in cmd))
    result = subprocess.run(cmd, cwd=HERE, **kw)
    if result.returncode != 0:
        die(f"명령이 실패했습니다 (코드 {result.returncode}).")
    return result


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_local(version):
    if not os.path.exists(os.path.join(HERE, "SmartWork_icon.ico")):
        die("windows 폴더에 SmartWork_icon.ico 가 없습니다.")
    iscc = next((p for p in ISCC_CANDIDATES if p and os.path.exists(p)), shutil.which("ISCC"))
    if not iscc:
        die("Inno Setup 6 (ISCC.exe)를 찾지 못했습니다. https://jrsoftware.org/isdl.php 에서 설치해 주세요.")
    for folder in ("build", "dist", "installer"):
        shutil.rmtree(os.path.join(HERE, folder), ignore_errors=True)
    print("\n1) 프로그램 묶는 중 (PyInstaller)...")
    run([sys.executable, "-m", "PyInstaller", "SmartWork.spec", "--noconfirm", "--clean"])
    print("\n2) 설치 파일 만드는 중 (Inno Setup)...")
    run([iscc, f"/DMyVersion={version}", "SmartWork.iss"])
    built = os.path.join(HERE, "installer", "SmartWork_Setup.exe")
    if not os.path.exists(built):
        die("installer\\SmartWork_Setup.exe 가 만들어지지 않았습니다.")
    final = os.path.join(HERE, "installer", f"SmartWork_Setup_{version}.exe")
    os.replace(built, final)
    return final


def git_tag_release(version, notes, dry_run=False):
    tag = f"v{version}"
    if notes:
        with open(NOTES_FILE, "w", encoding="utf-8") as f:
            f.write(notes.strip() + "\n")
    if dry_run:
        print(f"\n[--dry-run] 커밋/푸시하지 않았습니다. 준비된 버전: {version} ({tag})")
        return
    if not os.path.isdir(os.path.join(HERE, ".git")):
        die("windows 폴더가 Git 저장소로 초기화되지 않았습니다. 먼저 Git 원격 저장소를 연결해 주세요.")
    remote_check = subprocess.run(["git", "remote"], cwd=HERE, capture_output=True, text=True)
    if not remote_check.stdout.strip():
        die("Git remote(origin)가 설정되지 않았습니다. GitHub 저장소 연결 후 다시 실행해 주세요.")
    run(["git", "add", "-A"])
    diff_check = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=HERE)
    if diff_check.returncode != 0:
        run(["git", "commit", "-m", f"Release {tag}: {notes or f'SmartWork {version}'}"])
    tag_check = subprocess.run(["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
                               cwd=HERE, capture_output=True, text=True)
    if tag_check.returncode == 0:
        die(f"태그 {tag} 가 이미 존재합니다. --bump 옵션으로 버전을 0.0.1 올려 주세요.")
    run(["git", "tag", "-a", tag, "-m", notes or f"SmartWork {version}"])
    run(["git", "push", "origin", "HEAD"])
    run(["git", "push", "origin", tag])
    print(f"\n[완료] {tag} 태그를 푸시했습니다. GitHub Actions가 Windows 설치 파일을 빌드해 릴리스합니다.")


def main():
    ap = argparse.ArgumentParser(description="SmartWork 배포 도우미")
    ap.add_argument("--bump", action="store_true", help="APP_VERSION 을 0.0.1 자동 증가")
    ap.add_argument("--notes", default="", help="업데이트 창에 보여줄 바뀐 내용")
    ap.add_argument("--local", action="store_true", help="현재 Windows PC에서 직접 PyInstaller + Inno Setup 빌드")
    ap.add_argument("--no-upload", action="store_true", help="로컬 빌드만 하고 GitHub 에는 올리지 않음")
    ap.add_argument("--skip-build", action="store_true", help="이미 만든 installer 폴더의 파일로 올리기만")
    ap.add_argument("--dry-run", action="store_true", help="버전/노트만 갱신하고 git push는 생략")
    ap.add_argument("--force", action="store_true", help="현재 올라간 버전보다 높지 않아도 진행")
    args = ap.parse_args()

    version = read_version()
    if args.bump:
        old = version
        version = bump_patch_version(version)
        write_version(version)
        print(f"버전 0.0.1 상향: {old} -> {version}")

    tag = f"v{version}"
    print(f"배포할 버전: {version} (태그 {tag})")
    current = published_version()
    if current:
        print(f"지금 GitHub 에 올라간 최신 버전: {current.get('version')}")
        if not args.force and version_tuple(version) <= version_tuple(str(current.get("version", "0"))):
            die(f"APP_VERSION({version})이 이미 올라간 버전({current.get('version')})보다 높아야 업데이트가 잡힙니다. "
                "--bump 옵션으로 버전을 0.0.1 올려 주세요.")
    else:
        print("(지금 올라간 버전을 읽지 못했습니다. 인터넷/주소를 확인하세요. 계속 진행합니다.)")

    if not args.local and (os.name != "nt" or not args.no_upload):
        git_tag_release(version, args.notes.strip(), dry_run=args.dry_run)
        return

    out_dir = os.path.join(HERE, "installer")
    installer = os.path.join(out_dir, f"SmartWork_Setup_{version}.exe")
    if args.skip_build:
        if not os.path.exists(installer):
            die(f"{installer} 가 없습니다. --skip-build 없이 다시 실행해 주세요.")
    else:
        installer = build_local(version)

    digest = sha256_of(installer)
    info = {
        "version": version,
        "url": f"https://github.com/{REPO}/releases/download/{tag}/{os.path.basename(installer)}",
        "sha256": digest,
        "notes": args.notes.strip(),
    }
    info_path = os.path.join(out_dir, "version.json")
    with open(info_path, "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    print(f"\n3) version.json 만들기 완료: {info_path}\n   sha256 = {digest}")

    if args.no_upload:
        print("\n--no-upload: 올리지 않았습니다. installer 폴더의 두 파일을 릴리스에 직접 올려도 됩니다.")
        return
    if not shutil.which("gh"):
        die("GitHub CLI(gh)가 없습니다. https://cli.github.com 에서 설치하고 `gh auth login` 을 한 번 하세요.")
    print("\n4) GitHub 릴리스 올리는 중...")
    notes = args.notes.strip() or f"SmartWork {version}"
    run(["gh", "release", "create", tag, installer, info_path, "--repo", REPO,
         "--title", f"SmartWork {version}", "--notes", notes, "--latest"])

    print("\n5) 올라간 것 확인 중 (GitHub 반영에 잠시 걸릴 수 있어요)...")
    ok = False
    for _ in range(6):
        seen = published_version()
        if seen and str(seen.get("version")) == version and seen.get("sha256") == digest:
            ok = True
            break
        time.sleep(5)
    if ok:
        print(f"\n[완료] 이제 SmartWork 의 '업데이트 확인'에서 {version} 이(가) 자동으로 잡힙니다.")
    else:
        print("\n[주의] 올리기는 끝났지만 latest/download/version.json 이 아직 새 버전으로 보이지 않습니다.\n"
              f"       잠시 뒤 {LATEST_INFO} 를 브라우저로 열어 version 이 {version} 인지 확인하세요.")


if __name__ == "__main__":
    main()
