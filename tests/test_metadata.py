from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from rook_audiobook.authorization import verify_authorization
from rook_audiobook.errors import AuthorizationError
from rook_audiobook.inventory import probe_media
from rook_audiobook.metadata import CANONICAL_FIELDS, metadata_args, validate_metadata_roundtrip, validate_preflight_metadata
from rook_audiobook.planning import load_project
from rook_audiobook.processing import produce
from rook_audiobook.profiles import load_profile
from rook_audiobook.util import sha256_file
from tests.support import authorization, fixture, make_wav, write_json


CANONICAL={"title":"Synthetic Title","author":"Writer Identity","artist":"Artist Identity","narrator":"Narrator Identity","album":"Synthetic Album","copyright":"Copyright Synthetic","ai_disclosure":"AI-narrated synthetic fixture"}


class MetadataTests(unittest.TestCase):
    def test_original_wav_author_failure_is_reproduced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/"source.wav"; output=root/"generic.wav"; make_wav(source,duration=.5)
            subprocess.run(["ffmpeg","-nostdin","-hide_banner","-v","error","-i",str(source),"-c:a","pcm_s24le","-metadata","author=Writer Identity","-metadata","artist=Artist Identity","-metadata","narrator=Narrator Identity",str(output)],check=True)
            tags=probe_media(output)["format"].get("tags",{})
            self.assertEqual(tags.get("artist"),"Artist Identity"); self.assertNotIn("author",tags); self.assertNotIn("narrator",tags)

    def test_wav_mp3_m4b_container_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/"source.wav"; make_wav(source,duration=.5,rate=48000)
            cases={"wav":["-c:a","pcm_s24le"],"mp3":["-c:a","libmp3lame","-b:a","192k","-id3v2_version","3"],"m4b":["-c:a","aac","-b:a","160k"]}
            for container,codec in cases.items():
                output=root/f"roundtrip.{container}"; subprocess.run(["ffmpeg","-nostdin","-hide_banner","-v","error","-i",str(source),*codec,*metadata_args(CANONICAL,container),str(output)],check=True)
                sidecar=None
                if container in {"wav","m4b"}:
                    sidecar=output.with_suffix(output.suffix+".metadata.json"); write_json(sidecar,{"canonical_metadata":CANONICAL})
                result=validate_metadata_roundtrip(probe_media(output)["format"].get("tags",{}),CANONICAL,container,list(CANONICAL_FIELDS),sidecar)
                self.assertTrue(result["pass"],container); self.assertEqual(result["fields"]["ai_disclosure"]["status"],"mapped_and_verified")
            self.assertEqual(validate_metadata_roundtrip(probe_media(root/'roundtrip.wav')["format"].get("tags",{}),CANONICAL,"wav",list(CANONICAL_FIELDS),root/'roundtrip.wav.metadata.json')["fields"]["author"]["status"],"preserved_in_authorized_sidecar_manifest")

    def test_incorrect_metadata_value_fails(self):
        tags={"title":"Wrong","author":CANONICAL["author"],"artist":CANONICAL["artist"],"narrator":CANONICAL["narrator"],"album":CANONICAL["album"],"copyright":CANONICAL["copyright"],"comment":CANONICAL["ai_disclosure"]}
        result=validate_metadata_roundtrip(tags,CANONICAL,"mp3",list(CANONICAL_FIELDS),None)
        self.assertFalse(result["pass"]); self.assertEqual(result["fields"]["title"]["status"],"missing_required_metadata")

    def test_unsupported_container_requirement_rejected(self):
        with self.assertRaises(AuthorizationError): validate_preflight_metadata(CANONICAL,"flac",list(CANONICAL_FIELDS))

    def test_missing_required_metadata_rejected_before_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); pp,source=fixture(root); project=json.loads(pp.read_text()); project["metadata"].pop("narrator"); write_json(pp,project); auth,digest=authorization(root,pp,source)
            with self.assertRaisesRegex(AuthorizationError,"Missing required canonical metadata"):
                verify_authorization(load_project(pp),pp,load_profile("mono_narration"),auth,digest)
            self.assertFalse((pp.parent/"outputs").exists()); self.assertFalse((pp.parent/"audit").exists())

    def test_failed_synthetic_attempt_writes_diagnostic_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); pp,source=fixture(root); make_wav(source,duration=2.0,amplitude=0); project=json.loads(pp.read_text()); project["sections"][0]["sha256"]=sha256_file(source); write_json(pp,project); auth,digest=authorization(root,pp,source,auth_id="silent-failure")
            with self.assertRaises(Exception): produce(pp,"mono_narration",auth,digest)
            failure=pp.parent/"outputs"/"silent-failure.wav.failure.json"; self.assertTrue(failure.exists()); value=json.loads(failure.read_text()); self.assertEqual(value["status"],"FAILED"); self.assertFalse(value["approved_output"])

if __name__ == "__main__": unittest.main()
