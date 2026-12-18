from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from rook_audiobook.inventory import noise_window_samples, probe_media, audio_stream
from rook_audiobook.planning import dry_run_plan
from rook_audiobook.processing import produce
from rook_audiobook.profiles import list_profiles
from rook_audiobook.rights import validate_rights
from rook_audiobook.errors import AuthorizationError, ConfigurationError
from tests.support import authorization, fixture


class EngineTests(unittest.TestCase):
    def test_seven_profiles_present(self):
        self.assertEqual({p.id for p in list_profiles()},{"mono_narration","stereo_narration","stereo_music","spotify","kobo","acx_technical","m4b_authors_edition"})

    def test_noise_window_tracks_sample_rate(self):
        self.assertEqual(noise_window_samples(24000),2400); self.assertEqual(noise_window_samples(48000),4800)

    def test_unknown_rights_stay_unknown(self):
        result=validate_rights({}); self.assertFalse(result["commercially_cleared"]); self.assertEqual(result["voice"]["status"],"UNKNOWN")

    def test_dry_run_does_not_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_path,_=fixture(Path(tmp)); result=dry_run_plan(project_path,inspect_media=False)
            self.assertEqual(result["state"],"READ_ONLY_DRY_RUN"); self.assertFalse(result["processing_executed"]); self.assertFalse((project_path.parent/"outputs").exists())

    def test_valid_synthetic_production_and_replay_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,digest=authorization(root,project_path,source,end=.5,maximum=.5)
            result=produce(project_path,"mono_narration",auth,digest); output=Path(result["output"])
            self.assertTrue(output.exists()); self.assertTrue(Path(result["manifest"]).exists()); self.assertEqual(audio_stream(probe_media(output))["channels"],1)
            self.assertEqual(result["operations"]["requested"],["encode","measure","metadata","true_peak_manage"]); self.assertEqual(result["operations"]["executed"]["true_peak_method"],"static_gain")
            self.assertTrue(all(result["operations"]["validated"].values()))
            with self.assertRaises(AuthorizationError): produce(project_path,"mono_narration",auth,digest)

    def test_existing_output_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root); auth,digest=authorization(root,project_path,source); output=project_path.parent/"outputs"/"auth-1.wav"; output.parent.mkdir(); output.write_bytes(b"sentinel")
            with self.assertRaises(ConfigurationError): produce(project_path,"mono_narration",auth,digest)
            self.assertEqual(output.read_bytes(),b"sentinel"); self.assertFalse((project_path.parent/"audit").exists())

    def test_m4b_chapters_artwork_and_ai_disclosure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project_path,source=fixture(root)
            cover=root/"source"/"cover.png"; cover.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
            from rook_audiobook.util import sha256_file
            project=json.loads(project_path.read_text()); project["artwork"]={"path":str(cover),"sha256":sha256_file(cover)}; project["sections"][0]["gap_after_seconds"]=.1; project_path.write_text(json.dumps(project))
            auth,digest=authorization(root,project_path,source,end=.5,maximum=.5,auth_id="m4b",profile_id="m4b_authors_edition")
            result=produce(project_path,"m4b_authors_edition",auth,digest)
            checks=result["validation"]["checks"]; self.assertTrue(checks["chapter_count"]); self.assertTrue(checks["chapter_timing"]); self.assertTrue(checks["attached_artwork"]); self.assertTrue(checks["ai_disclosure"])
            fields=result["validation"]["metadata"]["fields"]; self.assertEqual(fields["author"]["status"],"preserved_in_authorized_sidecar_manifest"); self.assertEqual(fields["artist"]["status"],"embedded_and_verified")

if __name__ == "__main__": unittest.main()
