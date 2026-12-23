"""Versioned, portable backups and the flash codecs supported by this updater."""

from hashlib import sha256
from io import BytesIO
import json
import struct
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import user_data_v1
import user_data_v2


FORMAT = "OpenGP100 user backup"
FORMAT_VERSION = 1
MANIFEST = "manifest.json"
CODECS = {user_data_v1.SCHEMA: user_data_v1, user_data_v2.SCHEMA: user_data_v2}
# Schemas whose firmware finds everything it knows where the other one stored it: nothing has to be converted.
SAME_PLACES = ({user_data_v1.SCHEMA, user_data_v2.SCHEMA},)
MAX_BACKUP_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 8 * 1024 * 1024       # 198 presets with every effect they can hold
MAX_ASSET_BYTES = 8192
MAX_ASSETS = 25


def codec_for(schema):
    if type(schema) is not int or schema not in CODECS:
        raise ValueError(f"User-data schema {schema} is unsupported by this updater.")
    return CODECS[schema]


def reads_in_place(schema, other):
    return schema == other or any({schema, other} <= places for places in SAME_PLACES)


def create_backup(image, schema):
    state, assets = codec_for(schema).decode_image(image)
    restore_image((state, assets), schema)
    manifest = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "state": state,
        "assets": {name: sha256(data).hexdigest() for name, data in assets.items()},
    }
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, json.dumps(manifest, sort_keys=True, allow_nan=False, indent=2))
        for name, data in sorted(assets.items()):
            archive.writestr(name, data)
    return stream.getvalue()


def read_entry(archive, name, limit):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError(f"Backup entry {name} exceeds its size limit.")
    with archive.open(info) as stream:
        return stream.read(limit + 1)


def open_backup(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BACKUP_BYTES + 1)
    if len(data) > MAX_BACKUP_BYTES:
        raise ValueError("OpenGP100 backup exceeds its size limit.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            names = archive.namelist()
            if len(names) > MAX_ASSETS + 1 or len(names) != len(set(names)):
                raise ValueError("OpenGP100 backup contains duplicate or excess entries.")
            manifest = json.loads(read_entry(archive, MANIFEST, MAX_MANIFEST_BYTES))
            if (manifest["format"] != FORMAT or type(manifest["version"]) is not int
                    or manifest["version"] != FORMAT_VERSION):
                raise ValueError("Unsupported portable OpenGP100 backup version.")
            expected = manifest["assets"]
            if not isinstance(expected, dict) or set(names) != {MANIFEST, *expected}:
                raise ValueError("OpenGP100 backup entries do not match its manifest.")
            assets = {name: read_entry(archive, name, MAX_ASSET_BYTES) for name in expected}
            if any(sha256(data).hexdigest() != expected[name] for name, data in assets.items()):
                raise ValueError("OpenGP100 backup contains a damaged binary asset.")
            return manifest["state"], assets
    except (BadZipFile, KeyError, TypeError, UnicodeError, RuntimeError, json.JSONDecodeError) as error:
        raise ValueError("This file is not a valid portable OpenGP100 backup.") from error


def restore_image(content, schema):
    state, assets = content
    codec = codec_for(schema)
    try:
        image = codec.encode_image(state, assets)
        if codec.decode_image(image) != (state, assets):
            raise ValueError("Backup contains data that cannot be represented by the target schema.")
        return image
    except (KeyError, TypeError, AttributeError, OverflowError, struct.error) as error:
        raise ValueError("OpenGP100 backup contains invalid user-data records.") from error
