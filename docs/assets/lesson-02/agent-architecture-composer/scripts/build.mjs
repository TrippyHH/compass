import {spawnSync} from 'node:child_process';
import {buildComposer} from './composer.mjs';
buildComposer((directory,zipPath)=>{
const zip=spawnSync('python3',['-c','import pathlib,sys,zipfile\np=pathlib.Path(sys.argv[1])\nwith zipfile.ZipFile(sys.argv[2],"w",zipfile.ZIP_DEFLATED) as z:\n for f in sorted(p.rglob("*")):\n  if f.is_file(): z.write(f,f.relative_to(p))',directory,zipPath],{encoding:'utf8'});
if(zip.status!==0)throw new Error(zip.stderr||'打包需要 Python 3。');
});
