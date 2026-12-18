from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from rook_audiobook.authorization import verify_authorization
from rook_audiobook.errors import AuthorizationError, IntegrityError
from rook_audiobook.planning import load_project
from rook_audiobook.profiles import load_profile
from rook_audiobook.util import sha256_file
from tests.support import authorization, fixture, write_json


class AuthorizationTests(unittest.TestCase):
    def test_valid_preflight_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,digest=authorization(root,project_path,source)
            result=verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,digest)
            self.assertEqual(result["sections"][0]["duration_seconds"],1.0)
            self.assertFalse((project_path.parent/"outputs").exists()); self.assertFalse(Path(result["state_file"]).exists())

    def test_altered_authorization_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,digest=authorization(root,project_path,source)
            value=json.loads(auth.read_text()); value["approval_scope"]="altered"; write_json(auth,value)
            with self.assertRaises(AuthorizationError): verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,digest)

    def test_source_hash_change_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,digest=authorization(root,project_path,source); source.write_bytes(source.read_bytes()+b"x")
            with self.assertRaises(IntegrityError): verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,digest)

    def test_expired_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,_=authorization(root,project_path,source,expires_delta=-1); value=json.loads(auth.read_text()); value["issued_at"]="2020-01-01T00:00:00+00:00"; value["expires_at"]="2020-01-02T00:00:00+00:00"; write_json(auth,value)
            with self.assertRaises(AuthorizationError): verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,sha256_file(auth))

    def test_exact_rook001_scope_deviation_regression(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root,1678.0); auth,digest=authorization(root,project_path,source,end=1678.0,maximum=300.0,auth_id="rook001-full-chapter-regression")
            with self.assertRaisesRegex(AuthorizationError,"duration exceeded before processing"):
                verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,digest)
            self.assertFalse((project_path.parent/"outputs").exists()); self.assertFalse((project_path.parent/"audit").exists())

    def test_output_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,_=authorization(root,project_path,source); value=json.loads(auth.read_text()); value["authorized_destination"]=str(root/"escape.wav"); write_json(auth,value)
            with self.assertRaises(Exception): verify_authorization(load_project(project_path),project_path,load_profile("mono_narration"),auth,sha256_file(auth))

if __name__ == "__main__": unittest.main()
