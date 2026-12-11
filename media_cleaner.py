import subprocess,sys
from pathlib import Path
p=Path(sys.argv[1]).resolve()
assert p.is_file(), "File not found"
o=p.with_name(p.stem+"_clean"+p.suffix)
assert not o.exists(), "Output exists"
subprocess.run(["ffmpeg","-y","-i",str(p),"-map","0:v?","-map","0:a?","-map_metadata","-1","-map_chapters","-1","-c","copy",str(o)],check=True)
print("Saved:",o)
