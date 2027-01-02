"""Phase 14.1 security regression tests: Custom Niche Path Traversal Prevention.

Runs strictly against isolated temporary directories and temporary SQLite DB.
Never touches D:\\HUBIVE_DATA, persistent hubive_local.db, or live paid APIs.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="hubive_p14_1_"))
_OUT_DIR = _TMP_ROOT / "allowed_output"
_OUT_DIR.mkdir(parents=True, exist_ok=True)
_DB_PATH = _TMP_ROOT / "test_p14_1.db"

os.environ["HUBIVE_OUTPUT_DIR"] = str(_OUT_DIR)
os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["JWT_SECRET"] = "phase14-1-test-jwt-secret-key-at-least-32-chars"
os.environ["STORAGE_BACKEND"] = "local"
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["REGISTRATION_MODE"] = "open"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.engine_adapter import normalize_niche  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.storage import (  # noqa: E402
    InvalidStoragePathError,
    custom_niche_to_slug,
    ensure_contained_path,
    resolve_local_file,
    validate_custom_niche_name,
    validate_safe_segment,
)
from engines.base import BaseShortsEngine  # noqa: E402
from engines.custom import CustomEngine  # noqa: E402

LEGITIMATE_NAMES = [
    "Science",
    "Healthy Foods",
    "Mystery Stories",
    "Space Exploration",
    "Tech News",
]

MALICIOUS_NAMES = [
    "../../evil",
    "..\\..\\evil",
    "/tmp/evil",
    "C:\\Windows\\Temp\\evil",
    "../foo\\bar",
    "foo/../bar",
    "foo/bar",
    "foo\\bar",
    "",
    "   ",
    "Science\x00evil",
    "Science\nevil",
    "Science\tevil",
    "A" * 65,
    "A" * 200,
    "%2e%2e%2fevil",
    "Sci\uff0fence",      # fullwidth solidus Unicode trick
    "Sci\uff3cence",      # fullwidth reverse solidus
    "..",
    ".hidden",
    "D:evil",
    "bad<name>",
    "bad|name",
]


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _snapshot_parent_entries() -> set[str]:
    return {p.name for p in _TMP_ROOT.iterdir()}


def main() -> None:
    passed = 0
    failed = 0

    def run_test(name: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    before_entries = _snapshot_parent_entries()

    try:
        # 1. Legitimate custom niche names work end-to-end
        def test_legitimate_names():
            for name in LEGITIMATE_NAMES:
                v = validate_custom_niche_name(name)
                _assert(v == name, f"expected unchanged valid name {name!r}, got {v!r}")
                slug = custom_niche_to_slug(name)
                _assert(slug == name.lower().replace(" ", "_"), f"bad slug for {name!r}: {slug!r}")
                n, c = normalize_niche("custom", name)
                _assert(n == "custom" and c == name, f"normalize_niche failed for {name!r}: {(n, c)}")
                eng = CustomEngine(name, skip_legacy_upload=True)
                out_p = Path(eng.output_base).resolve()
                out_p.relative_to(_OUT_DIR.resolve())
                _assert(out_p.is_dir(), f"expected dir created inside root: {out_p}")
            # Also confirm built-in UI empty custom_niche_name still works
            _assert(normalize_niche("money", "") == ("money", None), "money + empty custom name must stay allowed")
            _assert(normalize_niche("custom", None) == ("custom", "General Shorts"), "custom + None must default")

        run_test("1. Legitimate custom niche names pass validation & create contained dirs", test_legitimate_names)

        # 2. All malicious names rejected by validator, normalize_niche, CustomEngine & BaseShortsEngine
        def test_malicious_rejected_everywhere():
            for bad in MALICIOUS_NAMES:
                for label, fn in (
                    ("validate_custom_niche_name", lambda b=bad: validate_custom_niche_name(b)),
                    ("custom_niche_to_slug", lambda b=bad: custom_niche_to_slug(b)),
                    ("normalize_niche(custom, bad)", lambda b=bad: normalize_niche("custom", b)),
                    ("CustomEngine(bad)", lambda b=bad: CustomEngine(b, skip_legacy_upload=True)),
                    ("BaseShortsEngine(bad)", lambda b=bad: BaseShortsEngine(b, skip_legacy_upload=True)),
                ):
                    rejected = False
                    try:
                        fn()
                    except InvalidStoragePathError:
                        rejected = True
                    _assert(rejected, f"{label} FAILED to reject malicious input: {bad!r}")

        run_test("2. All 23 malicious inputs rejected by validator, adapter & engines", test_malicious_rejected_everywhere)

        # 3. Verify zero directories or files were created outside _OUT_DIR
        def test_no_escape_created():
            after_entries = _snapshot_parent_entries()
            extra = after_entries - before_entries
            _assert(not extra, f"unexpected entries created outside allowed output root: {extra}")
            # Also verify ensure_contained_path rejects direct traversal
            for bad in ("../../evil", "/abs/path", "C:\\Windows", "a/b", "a\\b", ".."):
                ok_rejected = False
                try:
                    ensure_contained_path(_OUT_DIR, bad)
                except InvalidStoragePathError:
                    ok_rejected = True
                _assert(ok_rejected, f"ensure_contained_path failed to reject {bad!r}")

        run_test("3. No directories or files created outside allowed output root", test_no_escape_created)

        # 4. Symlink escape protection (skip gracefully if Windows lacks symlink privilege)
        def test_symlink_escape():
            outside = _TMP_ROOT / "outside_secret_dir"
            outside.mkdir(exist_ok=True)
            link_path = _OUT_DIR / "sym_escape"
            try:
                os.symlink(str(outside), str(link_path), target_is_directory=True)
            except (OSError, NotImplementedError):
                print("    [INFO] OS denied symlink creation without elevation; static guard verified")
                return
            rejected = False
            try:
                ensure_contained_path(_OUT_DIR, "sym_escape", "sub")
            except InvalidStoragePathError:
                rejected = True
            _assert(rejected, "ensure_contained_path must reject symlink directory")

        run_test("4. Symlink escape blocked by ensure_contained_path", test_symlink_escape)

        # 5. FastAPI HTTP 400 validation on POST /api/generate & GET /api/templates/{niche}
        def test_api_returns_400():
            eng_db = create_engine(f"sqlite:///{_DB_PATH.as_posix()}", connect_args={"check_same_thread": False}, future=True)
            run_migrations(eng_db)
            fac = sessionmaker(bind=eng_db, expire_on_commit=False)
            app = create_local_app(session_factory=fac, start_embedded_worker=False)
            try:
                with TestClient(app) as client:
                    reg = client.post("/api/auth/register", json={"email": "sec@hubive.test", "password": "StrongPassword123!"})
                    _assert(reg.status_code == 201, f"register failed: {reg.text}")
                    hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

                    for bad in ("../../evil", "..\\..\\evil", "C:\\Windows\\Temp\\evil", "/tmp/evil", "   ", "", "A" * 65, "Science\x00evil"):
                        r = client.post(
                            "/api/generate",
                            json={"niche": "custom", "custom_niche_name": bad, "template": "Test", "language": "en"},
                            headers=hdr,
                        )
                        _assert(r.status_code == 400, f"expected HTTP 400 for {bad!r}, got {r.status_code}: {r.text}")

                    # Valid custom niche succeeds (HTTP 200)
                    r_ok = client.post(
                        "/api/generate",
                        json={"niche": "custom", "custom_niche_name": "Space Exploration", "template": "Mars facts", "language": "en"},
                        headers=hdr,
                    )
                    _assert(r_ok.status_code == 200, f"valid custom niche failed: {r_ok.status_code} {r_ok.text}")

                    # Templates endpoint rejects invalid niche with 400
                    rt = client.get("/api/templates/..evil")
                    _assert(rt.status_code == 400, f"expected 400 on /api/templates/..evil, got {rt.status_code}")
            finally:
                eng_db.dispose()

        run_test("5. FastAPI endpoints return clean HTTP 400 for malicious custom_niche_name", test_api_returns_400)

        # 6. Existing storage validation preserved
        def test_existing_storage_validation():
            _assert(validate_safe_segment("money") == "money", "valid segment broken")
            _assert(resolve_local_file("money/does_not_exist.mp4", output_dir=str(_OUT_DIR)) is None, "missing file should return None")
            rejected = False
            try:
                resolve_local_file("money/../../secret.mp4", output_dir=str(_OUT_DIR))
            except InvalidStoragePathError:
                rejected = True
            _assert(rejected, "resolve_local_file traversal check broken")

        run_test("6. Existing storage validation remains intact", test_existing_storage_validation)

    finally:
        shutil.rmtree(_TMP_ROOT, ignore_errors=True)

    print(f"\nPhase 14.1 security tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
