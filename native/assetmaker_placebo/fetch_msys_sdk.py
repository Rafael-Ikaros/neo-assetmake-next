"""按固定官方MSYS2记录获取SDK数据，不执行包脚本、DLL或下载目录中的代码。

每个归档独立新目录；先核SHA再列出并校验路径/链接，再用本机可信bsdtar解包。
只合并ucrt64文件到新的SDK树，元数据/包安装脚本不执行、不进入运行包。
"""
import argparse
import hashlib
import json
from pathlib import Path,PurePosixPath
import re
import shutil
import subprocess
import uuid
from urllib.parse import urlparse
from urllib.request import Request,urlopen


def sha(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def run(lock,cache,sdk,tar):
    records=json.loads(lock.read_text(encoding='utf-8'))['packages']
    if sdk.exists():raise RuntimeError('SDK output must be a new empty directory')
    cache.mkdir(parents=True,exist_ok=True)
    roots=[]
    for record in records:
        if not re.fullmatch(r'[A-Za-z0-9_+.~\-]+',record['id']+'-'+record['version']):raise ValueError('unsafe package id')
        url=urlparse(record['url'])
        if url.scheme!='https' or url.hostname not in ('mirror.msys2.org','repo.msys2.org') or url.username:
            raise ValueError('only pinned official MSYS2 HTTPS archives are accepted')
        root=cache/(record['id']+'-'+record['version'])
        archive=root/'archive.pkg.tar.zst'
        if not root.exists():
            root.mkdir()
            with urlopen(Request(record['url'],headers={'User-Agent':'SDK-fetch/1.0'}),timeout=90) as response,archive.open('xb') as target:
                shutil.copyfileobj(response,target)
        if not archive.is_file() or sha(archive)!=record['sha256']:raise RuntimeError('archive SHA mismatch: '+record['id'])
        # Reuse only the hash-verified ARCHIVE, never a mutable old extraction.
        # Every SDK reconstruction gets a new empty extraction directory.
        extracted=root/('source-'+uuid.uuid4().hex)
        if not extracted.exists():
            listed=subprocess.run([str(tar),'-tf',str(archive)],capture_output=True,text=True,encoding='utf-8',errors='strict',timeout=60,check=True)
            for name in listed.stdout.splitlines():
                p=PurePosixPath(name.replace('\\','/'))
                if p.is_absolute() or '..' in p.parts or ':' in name:raise RuntimeError('unsafe archive path')
            # Windows bsdtar verbose dates/owner may use the console codepage.
            # Inspect only ASCII type/link markers as bytes, never decode an
            # owner string or silently weaken the strict filename validation.
            verbose=subprocess.run([str(tar),'-tvf',str(archive)],capture_output=True,timeout=60,check=True)
            if any(line.startswith((b'l',b'h')) or b' -> ' in line or b' link to ' in line for line in verbose.stdout.splitlines()):
                raise RuntimeError('archive links are not accepted')
            extracted.mkdir()
            subprocess.run([str(tar),'-xf',str(archive),'-C',str(extracted),'--no-same-owner','--no-same-permissions'],
                cwd=Path(__file__).resolve().parent,check=True,timeout=120)
        prefix=extracted/'ucrt64'
        if not prefix.is_dir():raise RuntimeError('missing ucrt64 prefix')
        roots.append((record,prefix))
    sdk.mkdir(parents=True)
    counts={}
    for record,prefix in roots:
        count=0
        for path in prefix.rglob('*'):
            if path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction()):raise RuntimeError('unexpected SDK link')
            if not path.is_file():continue
            target=sdk/path.relative_to(prefix)
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():
                if sha(target)!=sha(path):raise RuntimeError('non-identical package collision: '+str(target))
            else:shutil.copy2(path,target)
            count+=1
        counts[record['id']]=count
    inventory=[dict(path=p.relative_to(sdk).as_posix(),size=p.stat().st_size,sha256=sha(p))
        for p in sorted(sdk.rglob('*')) if p.is_file()]
    report=dict(status='verified_SDK_data_only',packages=records,files_per_package=counts,files=inventory,
        sdk=str(sdk),archive_scripts_executed=False,candidate_DLL_loaded=False)
    (sdk/'sdk-provenance.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=report['status'],files_per_package=counts,sdk=str(sdk))))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--lock',type=Path,required=True);p.add_argument('--cache',type=Path,required=True)
    p.add_argument('--sdk',type=Path,required=True);p.add_argument('--tar',type=Path,default=Path('C:/Windows/System32/tar.exe'))
    a=p.parse_args();run(a.lock.resolve(),a.cache.resolve(),a.sdk.resolve(),a.tar)
