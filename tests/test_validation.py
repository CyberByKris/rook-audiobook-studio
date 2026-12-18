from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from rook_audiobook.validation import verify_mp3_cbr
from tests.support import make_wav


class ValidationTests(unittest.TestCase):
    def test_packet_level_cbr_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/"source.wav"; output=root/"output.mp3"; make_wav(source,duration=1.0,rate=44100)
            subprocess.run(["ffmpeg","-nostdin","-hide_banner","-v","error","-i",str(source),"-c:a","libmp3lame","-b:a","192k",str(output)],check=True)
            evidence=verify_mp3_cbr(output,192000); self.assertTrue(evidence["cbr_verified"]); self.assertGreater(evidence["packet_count"],10)

if __name__ == "__main__": unittest.main()
