"""
.. module:: cryptography
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains cryptographic functions for working with encrypted
               configurations.

.. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Optional

import base64
import json
import os
import random
import secrets
import shutil
import tempfile

import yaml

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ccai.errors.exceptions import ConfigurationError, SemanticError

from ccai.configuration.configurationformat import ConfigurationFormat


# Version 1.0 documents derive their key from the keyphrase with :func:`generate_fernet_key`.  Version
# 2.0 documents store a per-document random salt and the parameters of a real key derivation function
# (scrypt or PBKDF2-HMAC-SHA256).  Readers accept both versions.  Writers produce 1.0 unless 2.0 is
# asked for, because configuration releases up to 1.3.x cannot read 2.0 documents.
ENCRYPTED_FORMAT_VERSION_1 = "1.0"
ENCRYPTED_FORMAT_VERSION_2 = "2.0"

SUPPORTED_ENCRYPTED_FORMAT_VERSIONS = (ENCRYPTED_FORMAT_VERSION_1, ENCRYPTED_FORMAT_VERSION_2)

KDF_SCRYPT = "scrypt"
KDF_PBKDF2_SHA256 = "pbkdf2-sha256"

SCRYPT_DEFAULT_N = 2 ** 15
SCRYPT_DEFAULT_R = 8
SCRYPT_DEFAULT_P = 1

PBKDF2_DEFAULT_ITERATIONS = 600000

KDF_SALT_LENGTH = 16

# Upper bounds for the KDF parameters read from a document, so a damaged or hostile document cannot
# make the reader spend unbounded memory or time deriving a key.
SCRYPT_MAX_N = 2 ** 20
SCRYPT_MAX_R = 32
SCRYPT_MAX_P = 16
PBKDF2_MAX_ITERATIONS = 10000000

def encode_key(key: bytes) -> str:
    rtnval = base64.b64encode(key)
    return rtnval


def decode_key(encoded_key: str) -> bytes:
    rtnval = base64.b64decode(encoded_key)
    return rtnval


def generate_fernet_key(keyphrase: str) -> str:
    """
        Generates a 'Fernet' encryption and decryption key from the 'keyphrase' provided.

        ..note: This is the version 1.0 derivation.  It is not a key derivation function: it has no salt
                and no work factor.  It is kept so version 1.0 documents stay readable.  Write version 2.0
                documents (``create_encrypted_configuration(..., version=ENCRYPTED_FORMAT_VERSION_2)``) or
                convert existing ones with :func:`reencrypt_configuration` for a salted, slow derivation.

        :param keyphrase: The keyphrase to use to generate the encryption and decryption key.

        :returns: The generated encryption and decryption key
    """
    
    rgen = random.Random(keyphrase)

    key_bytes = rgen.randbytes(32)

    key = base64.urlsafe_b64encode(key_bytes)

    return key


def create_kdf_info(kdf: str=KDF_SCRYPT) -> dict:
    """
        Creates the key derivation description stored in a version 2.0 document, with a new random salt.

        :param kdf: The key derivation function, ``KDF_SCRYPT`` or ``KDF_PBKDF2_SHA256``.

        :returns: The key derivation description.
    """

    salt = base64.b64encode(secrets.token_bytes(KDF_SALT_LENGTH)).decode("ascii")

    if kdf == KDF_SCRYPT:
        kdf_info = {"name": KDF_SCRYPT, "salt": salt, "n": SCRYPT_DEFAULT_N, "r": SCRYPT_DEFAULT_R, "p": SCRYPT_DEFAULT_P}
    elif kdf == KDF_PBKDF2_SHA256:
        kdf_info = {"name": KDF_PBKDF2_SHA256, "salt": salt, "iterations": PBKDF2_DEFAULT_ITERATIONS}
    else:
        errmsg = f"Unsupported key derivation function kdf={kdf!r}. Use {KDF_SCRYPT!r} or {KDF_PBKDF2_SHA256!r}."
        raise SemanticError(errmsg)

    return kdf_info


def _get_int_parameter(kdf_info: dict, name: str, minimum: int, maximum: int) -> int:
    """
        Reads an integer key derivation parameter from a document and checks its range.

        :raises: ConfigurationError
    """
    value = kdf_info.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum or value > maximum:
        errmsg = f"Encrypted configuration has an invalid key derivation parameter {name}={value!r}, expected {minimum}..{maximum}."
        raise ConfigurationError(errmsg)
    return value


def derive_fernet_key(keyphrase: str, kdf_info: dict) -> bytes:
    """
        Derives the 'Fernet' key of a version 2.0 document from the keyphrase and the key derivation
        description stored in the document.

        :param keyphrase: The keyphrase the document was encrypted with.
        :param kdf_info: The ``kdf`` member of the document.

        :returns: The url-safe base64 encoded key.
        :raises: ConfigurationError when the key derivation description is missing or invalid.
    """

    if not isinstance(kdf_info, dict):
        errmsg = "Encrypted configuration version 2.0 document has no valid 'kdf' member."
        raise ConfigurationError(errmsg)

    try:
        salt = base64.b64decode(kdf_info["salt"], validate=True)
    except (KeyError, TypeError, ValueError) as xcpt:
        errmsg = "Encrypted configuration version 2.0 document has no valid 'kdf.salt' member."
        raise ConfigurationError(errmsg) from xcpt

    if len(salt) < KDF_SALT_LENGTH:
        errmsg = f"Encrypted configuration salt is shorter than {KDF_SALT_LENGTH} bytes."
        raise ConfigurationError(errmsg)

    kdf_name = kdf_info.get("name")
    if kdf_name == KDF_SCRYPT:
        n = _get_int_parameter(kdf_info, "n", 2, SCRYPT_MAX_N)
        if n & (n - 1) != 0:
            errmsg = f"Encrypted configuration has an invalid scrypt parameter n={n}, it must be a power of 2."
            raise ConfigurationError(errmsg)
        r = _get_int_parameter(kdf_info, "r", 1, SCRYPT_MAX_R)
        p = _get_int_parameter(kdf_info, "p", 1, SCRYPT_MAX_P)
        kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    elif kdf_name == KDF_PBKDF2_SHA256:
        iterations = _get_int_parameter(kdf_info, "iterations", 1, PBKDF2_MAX_ITERATIONS)
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    else:
        errmsg = f"Encrypted configuration uses an unsupported key derivation function name={kdf_name!r}."
        raise ConfigurationError(errmsg)

    key_bytes = kdf.derive(keyphrase.encode("utf-8"))

    key = base64.urlsafe_b64encode(key_bytes)

    return key


def create_encrypted_configuration(key: Optional[str], plain_configuration: str, format: str=ConfigurationFormat.JSON, *,
                                   keyphrase: Optional[str]=None, version: str=ENCRYPTED_FORMAT_VERSION_1,
                                   kdf: str=KDF_SCRYPT) -> dict:
    """
        Creates an encrypted configuration document.

        :param key: The 'Fernet' key for a version 1.0 document, or ``None`` when a keyphrase is passed.
        :param plain_configuration: The configuration text to encrypt.
        :param format: The format of the configuration text, ``json`` or ``yaml``.
        :param keyphrase: The keyphrase to encrypt with, instead of a key.  Required for version 2.0.
        :param version: ``ENCRYPTED_FORMAT_VERSION_1`` (the default) or ``ENCRYPTED_FORMAT_VERSION_2``.  Version
                        2.0 stores a random per-document salt and derives the key with ``kdf``.  Readers on
                        configuration 1.3.x and earlier can only read version 1.0 documents.
        :param kdf: The key derivation function used for version 2.0, ``KDF_SCRYPT`` or ``KDF_PBKDF2_SHA256``.

        :returns: The encrypted configuration document.
        :raises: SemanticError when the arguments do not fit the requested version.
    """

    # Store the plain format string so the document can be written with yaml.safe_dump.
    format_value = ConfigurationFormat(format).value

    if key is not None and keyphrase is not None:
        errmsg = "The 'create_encrypted_configuration' function should be called with either 'key' or 'keyphrase' but not both."
        raise SemanticError(errmsg)

    if version == ENCRYPTED_FORMAT_VERSION_1:
        if keyphrase is not None:
            key = generate_fernet_key(keyphrase)
        if key is None:
            errmsg = "The 'create_encrypted_configuration' function requires a 'key' or a 'keyphrase'."
            raise SemanticError(errmsg)

        docinfo = {
            "version": ENCRYPTED_FORMAT_VERSION_1,
            "format": format_value,
            "encrypted_content": encrypt_content(key, plain_configuration)
        }

    elif version == ENCRYPTED_FORMAT_VERSION_2:
        if keyphrase is None:
            errmsg = "A version 2.0 encrypted configuration derives its key from a 'keyphrase', pass 'keyphrase' instead of 'key'."
            raise SemanticError(errmsg)

        kdf_info = create_kdf_info(kdf)
        doc_key = derive_fernet_key(keyphrase, kdf_info)

        docinfo = {
            "version": ENCRYPTED_FORMAT_VERSION_2,
            "format": format_value,
            "kdf": kdf_info,
            "encrypted_content": encrypt_content(doc_key, plain_configuration)
        }

    else:
        errmsg = f"Unsupported encrypted configuration version={version!r}, expected one of {SUPPORTED_ENCRYPTED_FORMAT_VERSIONS}."
        raise SemanticError(errmsg)

    return docinfo


def decrypt_configuration_document(docinfo: dict, key: Optional[str]=None, keyphrase: Optional[str]=None) -> str:
    """
        Decrypts the content of an encrypted configuration document of version 1.0 or 2.0.

        :param docinfo: The encrypted configuration document (it has an ``encrypted_content`` member).
        :param key: The 'Fernet' key of a version 1.0 document.
        :param keyphrase: The keyphrase the document was encrypted with (either version).

        :returns: The decrypted configuration text.
        :raises: ConfigurationError when no usable key was provided or the document version is unsupported.
    """

    if key is not None and keyphrase is not None:
        errmsg = "The 'decrypt_configuration_document' function should be called with either 'key' or 'keyphrase' but not both."
        raise SemanticError(errmsg)

    if key is None and keyphrase is None:
        errmsg = "Encrypted configuration content found but no key or keyphrase was provided."
        raise ConfigurationError(errmsg)

    # Documents written before the version member was checked are version 1.0.
    version = str(docinfo.get("version", ENCRYPTED_FORMAT_VERSION_1))

    if version == ENCRYPTED_FORMAT_VERSION_1:
        if keyphrase is not None:
            key = generate_fernet_key(keyphrase)
    elif version == ENCRYPTED_FORMAT_VERSION_2:
        if keyphrase is None:
            errmsg = "Encrypted configuration version 2.0 documents can only be decrypted with a keyphrase, not a key."
            raise ConfigurationError(errmsg)
        key = derive_fernet_key(keyphrase, docinfo.get("kdf"))
    else:
        errmsg = f"Unsupported encrypted configuration version={version!r}, expected one of {SUPPORTED_ENCRYPTED_FORMAT_VERSIONS}."
        raise ConfigurationError(errmsg)

    plain_content = decrypt_content(key, docinfo["encrypted_content"])

    return plain_content


def reencrypt_configuration(docinfo: dict, keyphrase: Optional[str]=None, *, key: Optional[str]=None,
                            new_keyphrase: Optional[str]=None, kdf: str=KDF_SCRYPT) -> dict:
    """
        Re-encrypts an encrypted configuration document as a version 2.0 document with a new random salt.

        :param docinfo: The encrypted configuration document, version 1.0 or 2.0.
        :param keyphrase: The keyphrase the document is encrypted with now.
        :param key: The 'Fernet' key of a version 1.0 document, instead of ``keyphrase``.
        :param new_keyphrase: The keyphrase for the new document, defaults to ``keyphrase``.
        :param kdf: The key derivation function for the new document.

        :returns: The version 2.0 document.
        :raises: SemanticError when no keyphrase is available for the new document.
    """

    if new_keyphrase is None:
        new_keyphrase = keyphrase

    if new_keyphrase is None:
        errmsg = "The 'reencrypt_configuration' function needs a 'keyphrase' or 'new_keyphrase' for the version 2.0 document."
        raise SemanticError(errmsg)

    if "format" not in docinfo:
        errmsg = "The encrypted configuration document has no 'format' member, so it cannot be re-encrypted."
        raise ConfigurationError(errmsg)

    format_value = docinfo["format"]

    plain_content = decrypt_configuration_document(docinfo, key=key, keyphrase=keyphrase)

    new_docinfo = create_encrypted_configuration(None, plain_content, format=format_value, keyphrase=new_keyphrase,
                                                 version=ENCRYPTED_FORMAT_VERSION_2, kdf=kdf)

    return new_docinfo


def reencrypt_configuration_file(config_file: str, keyphrase: Optional[str]=None, *, key: Optional[str]=None,
                                 new_keyphrase: Optional[str]=None, kdf: str=KDF_SCRYPT):
    """
        Re-encrypts an encrypted configuration file in place as a version 2.0 document.  The file keeps its
        format (``.json``, ``.yaml`` or ``.yml``) and its permissions; it is replaced atomically.

        ..note: Readers on configuration 1.3.x and earlier cannot read version 2.0 documents.

        :param config_file: Path to the encrypted configuration file.
        :param keyphrase: The keyphrase the file is encrypted with now.
        :param key: The 'Fernet' key of a version 1.0 file, instead of ``keyphrase``.
        :param new_keyphrase: The keyphrase for the new document, defaults to ``keyphrase``.
        :param kdf: The key derivation function for the new document.

        :raises: ConfigurationError when the file is not an encrypted configuration file.
    """

    _, fileext = os.path.splitext(config_file)

    with open(config_file, "r") as cf:
        if fileext in [".yaml", ".yml"]:
            docinfo = yaml.safe_load(cf)
        elif fileext == ".json":
            docinfo = json.load(cf)
        else:
            errmsg = f"Un-supported configuration file extension '{fileext}' for file '{config_file}'."
            raise ConfigurationError(errmsg)

    if not isinstance(docinfo, dict) or "encrypted_content" not in docinfo:
        errmsg = f"The configuration file '{config_file}' is not an encrypted configuration."
        raise ConfigurationError(errmsg)

    new_docinfo = reencrypt_configuration(docinfo, keyphrase, key=key, new_keyphrase=new_keyphrase, kdf=kdf)

    config_dir = os.path.dirname(os.path.abspath(config_file))
    tmp_fd, tmp_path = tempfile.mkstemp(prefix=".reencrypt-", suffix=fileext, dir=config_dir)
    try:
        with os.fdopen(tmp_fd, "w") as tf:
            if fileext == ".json":
                json.dump(new_docinfo, tf, indent=4)
            else:
                yaml.safe_dump(new_docinfo, tf)
        shutil.copymode(config_file, tmp_path)
        os.replace(tmp_path, config_file)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return


def encrypt_content(key: str, plain_content: str) -> str:
    """
        Takes a plain content string and encrypts it with the key provided.  Then it
        converts the encrypted content to a base64 encoded str.
    """
    
    cryptor = Fernet(key)

    # Before we can encrypt the configuration content, we need to convert it to bytes
    plain_bytes = plain_content.encode("utf-8")

    # Encrypt the content with the key
    cypherbytes = cryptor.encrypt(plain_bytes)

    # Convert the cypher bytes to a base 64 str
    encrypted_content = base64.b64encode(cypherbytes).decode("utf-8")

    return encrypted_content


def decrypt_content(key: str, encrypted_content: str) -> str:
    """
        Takes a base64 encoded and encrypted content string and decodes the content into bytes.  Then
        it decrypts the content and encodes the result as a str
    """

    cryptor = Fernet(key)

    # Encrypted content is b64 encoded so decode it first into bytes
    cipherbytes = base64.b64decode(encrypted_content.encode("utf-8"))

    # Now we can decrypt the 
    plainbytes = cryptor.decrypt(cipherbytes)

    # Convert the plaing bytes to a str
    plaincontent = plainbytes.decode("utf-8")

    return plaincontent

