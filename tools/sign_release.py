"""Project-specific key management; delegate packaging/signing to the official tool."""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from keyring.backends.Windows import WinVaultKeyring

ROOT=Path(__file__).resolve().parents[1]
REPO='suntuttle/shopping-collector'
SERVICE='ShoppingCollector.Signing'
KEY=Path(os.environ['LOCALAPPDATA'])/'ShoppingCollectorPublisher/signing/suntuttle-shopping-collector.pem'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['init','release','backup','restore'])
    parser.add_argument('--backup-file',type=Path)
    args,remaining=parser.parse_known_args()
    vault=WinVaultKeyring()
    if args.command in ('backup','restore'):
        target=args.backup_file
        if target is None or target.resolve().is_relative_to(ROOT):raise RuntimeError('Select a backup file outside the repository.')
        if args.command=='backup':
            password=vault.get_password(SERVICE,REPO)
            if not password or not KEY.exists():raise RuntimeError('The local signing key and vault entry are required.')
            key=serialization.load_pem_private_key(KEY.read_bytes(),password.encode())
            backup_password=getpass.getpass('New offline backup password (store separately): ')
            if len(backup_password)<16 or backup_password!=getpass.getpass('Confirm backup password: '):raise RuntimeError('Passwords must match and contain at least 16 characters.')
            with target.open('xb') as stream:stream.write(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.BestAvailableEncryption(backup_password.encode())))
            print('Encrypted key backup created. Store its password separately.');return
        if KEY.exists():raise RuntimeError('A local key already exists; restore is restricted to a fresh publisher. Do not overwrite an existing key.')
        key=serialization.load_pem_private_key(target.read_bytes(),getpass.getpass('Offline backup password: ').encode())
        public=base64.b64encode(key.public_key().public_bytes_raw()).decode()
        if public!=(ROOT/'deployment/signing-public-key.txt').read_text().strip():raise RuntimeError('Backup key does not match this product public key.')
        KEY.parent.mkdir(parents=True,exist_ok=True)
        subprocess.run(['icacls',str(KEY.parent),'/inheritance:r','/grant:r',getpass.getuser()+':(OI)(CI)F'],check=True,capture_output=True)
        password=secrets.token_urlsafe(48);vault.set_password(SERVICE,REPO,password)
        with KEY.open('xb') as stream:stream.write(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.BestAvailableEncryption(password.encode())))
        print('Matching product key restored into local encrypted storage and Windows Vault.');return
    if args.command=='init':
        KEY.parent.mkdir(parents=True,exist_ok=True)
        # Restrict inheritance before creating the encrypted private key.
        subprocess.run(['icacls',str(KEY.parent),'/inheritance:r','/grant:r',getpass.getuser()+':(OI)(CI)F'],check=True,capture_output=True)
        password=vault.get_password(SERVICE,REPO)
        if KEY.exists():
            if not password:raise RuntimeError('Existing key has no vault password; recover it securely.')
            key=serialization.load_pem_private_key(KEY.read_bytes(),password.encode())
        else:
            if password:raise RuntimeError('A vault entry already exists; restore its key instead of replacing it.')
            password=secrets.token_urlsafe(48);key=Ed25519PrivateKey.generate()
            vault.set_password(SERVICE,REPO,password)
            with KEY.open('xb') as stream:
                stream.write(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.BestAvailableEncryption(password.encode())))
        public=base64.b64encode(key.public_key().public_bytes_raw()).decode()
        (ROOT/'deployment/signing-public-key.txt').write_text(public+'\n',encoding='ascii')
        print('Project public key:',public)
        return
    password=vault.get_password(SERVICE,REPO)
    if not password or not KEY.exists():raise RuntimeError('Initialize or recover the local signing key first.')
    tool=ROOT/'vendor/source/tools/publish.py'
    if not tool.is_file():raise RuntimeError('Fetch the pinned official build tools first.')
    env=dict(os.environ);env['UPDATER_SIGNING_PASSWORD']=password
    completed=subprocess.run([sys.executable,str(tool),'release','--private-key',str(KEY),*remaining],env=env)
    raise SystemExit(completed.returncode)


if __name__=='__main__':main()
