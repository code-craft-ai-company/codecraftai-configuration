"""
.. module:: test_mythos_regressions
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Regression tests for the December 2026 Mythos findings in codecraftai-configuration.

    Tests that need a fresh ThisApplication singleton run their scenario in a child interpreter (the
    configuration/app state is process global and one-shot).  No network access: HTTP scenarios use a
    loopback http.server; MongoDB/CouchDB use fakes.

.. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


import http.server
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest

from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[4]
PACKAGE_PATHS = [
    REPO_ROOT / "source" / "packages",
    REPO_ROOT / ".venv" / "src",
    REPO_ROOT / ".venv" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages",
]
for pkg_path in PACKAGE_PATHS:
    if pkg_path.exists():
        sys.path.insert(0, str(pkg_path))


import yaml

from ccai.errors.exceptions import ConfigurationError

from ccai.configuration.configurationformat import ConfigurationFormat
from ccai.configuration.configurationloader import ConfigurationLoader, TOP_LEVEL_SCHEMA_LOADERS
from ccai.configuration.cryptography import (
    ENCRYPTED_FORMAT_VERSION_1,
    ENCRYPTED_FORMAT_VERSION_2,
    KDF_PBKDF2_SHA256,
    KDF_SCRYPT,
    create_encrypted_configuration,
    decrypt_configuration_document,
    generate_fernet_key,
    reencrypt_configuration,
    reencrypt_configuration_file,
)
from ccai.configuration.normalize import split_and_normalize_source_list
from ccai.configuration.schemas.cloudprovisioningconfigschema import (
    load_cloud_dns_records_block,
    load_cloud_load_balancers_block,
    load_cloud_networks_block,
    load_cloud_security_groups_block,
)
from ccai.configuration.schemas.workloadprovisioningconfigschema import load_workload_jobs_block
from ccai.configuration.sources import httpsource
from ccai.configuration.sources.couchdbsource import CouchDBSource
from ccai.configuration.sources.mongodbsource import MongoDBSource
from ccai.configuration.synchronization.couchdbconfigsynchronizer import CouchDbConfigSynchronizer
from ccai.configuration.synchronization.directoryconfigsynchronizer import DirectoryConfigSynchronizer
from ccai.configuration.synchronization.githubconfigsynchronizer import GithubConfigSynchronizer
from ccai.configuration.synchronization import githubconfigsynchronizer
from ccai.configuration.synchronization.mongodbconfigsynchronizer import MongoDbConfigSynchronizer


# Encrypted configuration documents written by codecraftai-configuration 1.3.1 (the release before the
# version 2.0 format) with generate_fernet_key("mythos-release-1.3-fixture-phrase").  The contents are
# test fixtures, not real credentials.
RELEASE_1_3_KEYPHRASE = "mythos-release-1.3-fixture-phrase"
RELEASE_1_3_YAML_DOCUMENT = {
    "version": "1.0",
    "format": "yaml",
    "encrypted_content": (
        "Z0FBQUFBQnJFNlBUNGhQMGUxdGhHS0pieFlkSDIxWGJTTXFzc3cycW1aTDBhazYxU3YzTFBkMjFxNmR2SmdOZ2F2Z2c2RFlCMmFHenVy"
        "RnhJemFObF9LRkNONGMtZ0NHSDhTaDY4ODFKdnB2LTc2YmozbFY0bHpkZ25PaTYyTkp6emxyY2VWWVFUZnFDd3ZpRnRRMVNuVnBXUEUy"
        "NzZoTTR3SUFIMlR2WnQ1TDVPaTZIa2U4Q3pCbnB3VzVpdUduY0diekpIakVFUHNTT1BFUEFqT1ZJaW1tS0QwZ0VrdmF3dz09"
    ),
}
RELEASE_1_3_YAML_PLAIN = {
    "credentials": [
        {"identifier": "fixture", "category": "basic", "username": "fixture-user", "password": "fixture-password"}
    ]
}
RELEASE_1_3_JSON_DOCUMENT = {
    "version": "1.0",
    "format": "json",
    "encrypted_content": (
        "Z0FBQUFBQnJFNlBUT3kzWi1ER2lOVFh6MFlUOUZIMVM0Uy1VVmFJMElrc3JlNEZRWjFCa0JnZHVRdUJxYUxfYUhNbkhNNVFDcG5zNmVX"
        "WEItRGViU0c0dW10eHdCVlpVc2NEeE45SnJ3RXNHNVd4Y2x0OTFJYTA9"
    ),
}
RELEASE_1_3_JSON_PLAIN = {"a": 1, "b": [1, 2]}



def _without_drive(paths):
    """
        The scenario child runs in a temporary directory, which on Windows can be on a different drive
        than the test process; a rooted path such as '/srv/x' then resolves with that drive's letter.
        Compare paths without the drive.
    """
    return [os.path.splitdrive(p)[1] if "://" not in p else p for p in paths]

def _run_app_scenario(code: str, extra_env: dict) -> dict:
    """
        Runs 'code' in a fresh interpreter with 'extra_env' added to the environment.  The code
        must print one JSON object on its last stdout line.
    """
    env = dict(os.environ)
    for k in list(env.keys()):
        if k.startswith("AM_"):
            del env[k]
    env.update(extra_env)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "source" / "packages"), env.get("PYTHONPATH", "")])
    with tempfile.TemporaryDirectory() as workdir:
        proc = subprocess.run([sys.executable, "-B", "-c", textwrap.dedent(code)], env=env, cwd=workdir,
                              capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"scenario failed rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    rtnval = json.loads(proc.stdout.strip().splitlines()[-1])
    return rtnval


# Indented like the scenario bodies below so textwrap.dedent works on the concatenation.
APP_PRELUDE = """
            import json, os, tempfile
            presence = tempfile.mkdtemp()
            from ccai.configuration.configurationsettings import establish_configuration_settings
            establish_configuration_settings(name="mythosverify", presence_dir=presence)
            from ccai.configuration.configurationvariables import resolve_configuration_variables, ConfigVariables, CONFIGURATION_MAPS
"""


class TestMYT037DeclaredConvertersApplied(unittest.TestCase):

    def test_env_lists_and_bools_are_converted(self):
        code = APP_PRELUDE + """
            resolve_configuration_variables()
            print(json.dumps({
                "names": ConfigVariables.AM_CONFIG_CREDENTIAL_NAMES,
                "require_landscape": ConfigVariables.AM_CONFIG_REQUIRE_LANDSCAPE,
                "use_landscape": ConfigVariables.AM_CONFIG_USE_LANDSCAPE,
                "runtime_sources": ConfigVariables.AM_CONFIG_RUNTIME_SOURCES,
                "landscape_sources": ConfigVariables.AM_CONFIG_LANDSCAPE_SOURCES,
            }))
        """
        result = _run_app_scenario(code, {
            "AM_CONFIG_CREDENTIAL_NAMES": "cred-a;cred-b",
            "AM_CONFIG_REQUIRE_LANDSCAPE": "false",
            "AM_CONFIG_RUNTIME_SOURCES": "/srv/cfgA;/srv/cfgB",
            "AM_CONFIG_LANDSCAPE_SOURCES": "/srv/cfgC, https://cfg.example.com/base",
        })
        self.assertEqual(result["names"], ["cred-a", "cred-b"])
        self.assertIs(result["require_landscape"], False)
        self.assertIs(result["use_landscape"], False)
        self.assertEqual(_without_drive(result["runtime_sources"]), _without_drive([os.path.abspath("/srv/cfgA"), os.path.abspath("/srv/cfgB")]))
        self.assertEqual(_without_drive(result["landscape_sources"]), _without_drive([os.path.abspath("/srv/cfgC"), "https://cfg.example.com/base"]))
        return

    def test_child_process_reads_back_list_overrides(self):
        """
            this-app exports list overrides comma-joined; a child process must read back the same items.
        """
        code = APP_PRELUDE + """
            import subprocess, sys
            from ccai.configuration.optionoverrides import ConfigOptionOverrides
            ConfigOptionOverrides.override_config_landscape_names(["lab-a", "lab-b"])
            ConfigOptionOverrides.override_config_dataprofile_sources(["/srv/profiles", "https://cfg.example.com/p"])
            child_code = (
                "import json, tempfile\\n"
                "from ccai.configuration.configurationsettings import establish_configuration_settings\\n"
                "establish_configuration_settings(name='mythosverify', presence_dir=tempfile.mkdtemp())\\n"
                "from ccai.configuration.configurationvariables import resolve_configuration_variables, ConfigVariables\\n"
                "resolve_configuration_variables()\\n"
                "print(json.dumps({'names': ConfigVariables.AM_CONFIG_LANDSCAPE_NAMES,"
                " 'sources': ConfigVariables.AM_CONFIG_DATAPROFILE_SOURCES}))\\n"
            )
            child = subprocess.run([sys.executable, "-B", "-c", child_code], capture_output=True, text=True)
            print(child.stdout.strip().splitlines()[-1] if child.returncode == 0 else json.dumps({"stderr": child.stderr}))
        """
        result = _run_app_scenario(code, {})
        self.assertEqual(result.get("names"), ["lab-a", "lab-b"], result)
        self.assertEqual(_without_drive(result.get("sources") or []), _without_drive([os.path.abspath("/srv/profiles"), "https://cfg.example.com/p"]), result)
        return


class TestMYT208KeyphraseNotExported(unittest.TestCase):

    def test_keyphrase_is_not_inherited_by_child_processes(self):
        code = APP_PRELUDE + """
            import subprocess, sys
            resolve_configuration_variables()
            from ccai.configuration.configurationmaps import resolve_configuration_maps
            os.makedirs(os.path.join(presence, "config", "credentials"))
            with open(os.path.join(presence, "config", "credentials", "default-credentials.yaml"), "w") as f:
                f.write("credentials: []\\n")
            resolve_configuration_maps(use_credentials=True, use_dataprofiles=False, use_landscape=False,
                                       use_runtime=False, use_topology=False, keyphrase="s3cret-phrase")
            child = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('AM_CONFIG_PASS_PHRASE'))"],
                                   capture_output=True, text=True).stdout.strip()
            print(json.dumps({"parent_env": os.environ.get("AM_CONFIG_PASS_PHRASE"), "child_env": child}))
        """
        result = _run_app_scenario(code, {})
        self.assertIsNone(result["parent_env"])
        self.assertEqual(result["child_env"], "None")
        return

    def test_environment_keyphrase_is_removed_after_reading(self):
        code = APP_PRELUDE + """
            resolve_configuration_variables()
            print(json.dumps({"parent_env": os.environ.get("AM_CONFIG_PASS_PHRASE"),
                              "resolved_matches": ConfigVariables.AM_CONFIG_PASS_PHRASE == "env-test-phrase"}))
        """
        result = _run_app_scenario(code, {"AM_CONFIG_PASS_PHRASE": "env-test-phrase"})
        self.assertIsNone(result["parent_env"])
        self.assertTrue(result["resolved_matches"])
        return


class TestMYT329DefaultConfigurationHonoured(unittest.TestCase):

    def test_default_configuration_reaches_runtime_map_after_early_import(self):
        code = """
            import json, tempfile
            from ccai.configuration.configurationvariables import CONFIGURATION_MAPS
            from ccai.configuration.configurationsettings import establish_configuration_settings
            establish_configuration_settings(name="mythosverify", presence_dir=tempfile.mkdtemp(),
                                             default_configuration={"version": "9.9.9", "custom": True})
            rmap = CONFIGURATION_MAPS.RUNTIME_CONFIGURATION_MAP
            print(json.dumps({"version": rmap["version"], "custom": "custom" in rmap}))
        """
        result = _run_app_scenario(code, {})
        self.assertEqual(result["version"], "9.9.9")
        self.assertTrue(result["custom"])
        return


class TestMYT332RequirementOverridesAreBools(unittest.TestCase):

    def test_false_requirements_do_not_turn_configs_on(self):
        code = APP_PRELUDE + """
            from ccai.configuration.optionoverrides import ConfigOptionOverrides
            ConfigOptionOverrides.override_configuration_requirements(require_landscape=True)
            resolve_configuration_variables()
            print(json.dumps({
                "require_credentials": ConfigVariables.AM_CONFIG_REQUIRE_CREDENTIALS,
                "use_credentials": ConfigVariables.AM_CONFIG_USE_CREDENTIALS,
                "use_topology": ConfigVariables.AM_CONFIG_USE_TOPOLOGY,
                "use_landscape": ConfigVariables.AM_CONFIG_USE_LANDSCAPE,
            }))
        """
        result = _run_app_scenario(code, {})
        self.assertIs(result["require_credentials"], False)
        self.assertIs(result["use_credentials"], False)
        self.assertIs(result["use_topology"], False)
        self.assertIs(result["use_landscape"], True)
        return


class TestMYT883DuplicateCredentialIdentifiers(unittest.TestCase):
    """
        D30: credential identifiers must be unique across credentials documents; a duplicate raises a
        ConfigurationError that names both documents.
    """

    def test_duplicate_identifier_across_documents_raises(self):
        code = APP_PRELUDE + """
            from ccai.configuration.optionoverrides import ConfigOptionOverrides
            from ccai.configuration.configurationmaps import resolve_configuration_maps
            cdir = os.path.join(presence, "config", "credentials")
            os.makedirs(cdir)
            with open(os.path.join(cdir, "site.yaml"), "w") as f:
                f.write("credentials:\\n- {identifier: adm, category: basic, username: a, password: pw-first-doc}\\n")
            override = os.path.join(presence, "user.yaml")
            with open(override, "w") as f:
                f.write("credentials:\\n- {identifier: adm, category: basic, username: a, password: pw-second-doc}\\n")
            ConfigOptionOverrides.override_config_credentials_names(["site"])
            ConfigOptionOverrides.override_config_credentials_files([override])
            resolve_configuration_variables()
            err = None
            try:
                resolve_configuration_maps(use_dataprofiles=False, use_landscape=False, use_runtime=False, use_topology=False)
            except BaseException as xcpt:   # scenario reporting only
                err = {"type": type(xcpt).__name__, "message": str(xcpt)}
            print(json.dumps({"error": err, "override": override}))
        """
        result = _run_app_scenario(code, {})
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["error"]["type"], "ConfigurationError")
        self.assertIn("'adm'", result["error"]["message"])
        self.assertIn("site", result["error"]["message"])
        self.assertIn(result["override"], result["error"]["message"])
        self.assertNotIn("pw-first-doc", result["error"]["message"])
        self.assertNotIn("pw-second-doc", result["error"]["message"])
        return

    def test_unique_identifiers_across_documents_load(self):
        code = APP_PRELUDE + """
            from ccai.configuration.optionoverrides import ConfigOptionOverrides
            from ccai.configuration.configurationmaps import resolve_configuration_maps
            cdir = os.path.join(presence, "config", "credentials")
            os.makedirs(cdir)
            with open(os.path.join(cdir, "site.yaml"), "w") as f:
                f.write("credentials:\\n- {identifier: adm, category: basic, username: a, password: one}\\n")
            override = os.path.join(presence, "user.yaml")
            with open(override, "w") as f:
                f.write("credentials:\\n- {identifier: ops, category: basic, username: b, password: two}\\n")
            ConfigOptionOverrides.override_config_credentials_names(["site"])
            ConfigOptionOverrides.override_config_credentials_files([override])
            resolve_configuration_variables()
            resolve_configuration_maps(use_dataprofiles=False, use_landscape=False, use_runtime=False, use_topology=False)
            from ccai.credentials.credentialmanager import CredentialManager
            mgr = CredentialManager()
            mgr.load_credentials(CONFIGURATION_MAPS.CREDENTIAL_CONFIGURATION_MAP)
            print(json.dumps({"identifiers": sorted(mgr.credentials.keys())}))
        """
        result = _run_app_scenario(code, {})
        self.assertEqual(result["identifiers"], ["adm", "ops"])
        return


class TestMYT209EncryptedFormatVersions(unittest.TestCase):

    def setUp(self):
        self.tdir = tempfile.TemporaryDirectory()
        return

    def tearDown(self):
        self.tdir.cleanup()
        return

    def _write_json(self, name: str, doc: dict) -> str:
        path = os.path.join(self.tdir.name, name)
        with open(path, "w") as fh:
            json.dump(doc, fh)
        return path

    def test_release_1_3_documents_still_decrypt_unchanged(self):
        loader = ConfigurationLoader([])
        yaml_path = self._write_json("release13-yaml.json", RELEASE_1_3_YAML_DOCUMENT)
        json_path = self._write_json("release13-json.json", RELEASE_1_3_JSON_DOCUMENT)
        self.assertEqual(loader.load_configuration_from_file(yaml_path, keyphrase=RELEASE_1_3_KEYPHRASE), RELEASE_1_3_YAML_PLAIN)
        self.assertEqual(loader.load_configuration_from_file(json_path, keyphrase=RELEASE_1_3_KEYPHRASE), RELEASE_1_3_JSON_PLAIN)

        key = generate_fernet_key(RELEASE_1_3_KEYPHRASE)
        self.assertEqual(loader.load_configuration_from_file(json_path, key=key), RELEASE_1_3_JSON_PLAIN)

        loader = ConfigurationLoader([f"dir://{self.tdir.name}"])
        _, info = loader.load_configuration_by_name("release13-yaml", keyphrase=RELEASE_1_3_KEYPHRASE)
        self.assertEqual(info, RELEASE_1_3_YAML_PLAIN)
        return

    def test_default_written_version_is_1_0(self):
        doc = create_encrypted_configuration(None, "a: 1\n", format=ConfigurationFormat.YAML, keyphrase="phrase-one")
        self.assertEqual(doc["version"], ENCRYPTED_FORMAT_VERSION_1)
        self.assertNotIn("kdf", doc)
        key = generate_fernet_key("phrase-one")
        self.assertEqual(decrypt_configuration_document(doc, key=key), "a: 1\n")
        return

    def test_version_2_round_trip_with_each_kdf(self):
        for kdf, expected in ((KDF_SCRYPT, {"n": 2 ** 15, "r": 8, "p": 1}), (KDF_PBKDF2_SHA256, {"iterations": 600000})):
            doc = create_encrypted_configuration(None, "a: 1\n", format=ConfigurationFormat.YAML,
                                                 keyphrase="phrase-two", version=ENCRYPTED_FORMAT_VERSION_2, kdf=kdf)
            self.assertEqual(doc["version"], ENCRYPTED_FORMAT_VERSION_2)
            self.assertEqual(doc["kdf"]["name"], kdf)
            for pname, pvalue in expected.items():
                self.assertEqual(doc["kdf"][pname], pvalue)
            path = os.path.join(self.tdir.name, f"v2-{kdf}.yaml")
            with open(path, "w") as fh:
                yaml.safe_dump(doc, fh)
            loaded = ConfigurationLoader([]).load_configuration_from_file(path, keyphrase="phrase-two")
            self.assertEqual(loaded, {"a": 1})
        return

    def test_version_2_salt_is_per_document(self):
        doc_a = create_encrypted_configuration(None, "{}", keyphrase="same-phrase", version=ENCRYPTED_FORMAT_VERSION_2)
        doc_b = create_encrypted_configuration(None, "{}", keyphrase="same-phrase", version=ENCRYPTED_FORMAT_VERSION_2)
        self.assertNotEqual(doc_a["kdf"]["salt"], doc_b["kdf"]["salt"])
        return

    def test_version_2_needs_a_keyphrase(self):
        doc = create_encrypted_configuration(None, "{}", keyphrase="phrase-three", version=ENCRYPTED_FORMAT_VERSION_2)
        with self.assertRaises(ConfigurationError):
            decrypt_configuration_document(doc, key=generate_fernet_key("phrase-three"))
        return

    def test_unknown_version_is_rejected(self):
        doc = dict(RELEASE_1_3_JSON_DOCUMENT)
        doc["version"] = "9.0"
        with self.assertRaises(ConfigurationError):
            decrypt_configuration_document(doc, keyphrase=RELEASE_1_3_KEYPHRASE)
        return

    def test_reencrypt_document_and_file(self):
        new_doc = reencrypt_configuration(RELEASE_1_3_JSON_DOCUMENT, RELEASE_1_3_KEYPHRASE, new_keyphrase="new-phrase")
        self.assertEqual(new_doc["version"], ENCRYPTED_FORMAT_VERSION_2)
        self.assertEqual(json.loads(decrypt_configuration_document(new_doc, keyphrase="new-phrase")), RELEASE_1_3_JSON_PLAIN)

        path = os.path.join(self.tdir.name, "creds.yaml")
        with open(path, "w") as fh:
            yaml.safe_dump(RELEASE_1_3_YAML_DOCUMENT, fh)
        reencrypt_configuration_file(path, RELEASE_1_3_KEYPHRASE)
        with open(path) as fh:
            stored = yaml.safe_load(fh)
        self.assertEqual(stored["version"], ENCRYPTED_FORMAT_VERSION_2)
        self.assertEqual(ConfigurationLoader([]).load_configuration_from_file(path, keyphrase=RELEASE_1_3_KEYPHRASE),
                         RELEASE_1_3_YAML_PLAIN)
        self.assertEqual(sorted(os.listdir(self.tdir.name)), ["creds.yaml"])
        return


class TestMYT330EncryptedDocumentIsYamlSafe(unittest.TestCase):

    def test_encrypted_configuration_round_trips_through_safe_yaml(self):
        key = generate_fernet_key("a-long-random-test-keyphrase")
        doc = create_encrypted_configuration(key=key, plain_configuration="a: 1\n", format=ConfigurationFormat.YAML)
        self.assertIs(type(doc["format"]), str)
        with tempfile.TemporaryDirectory() as tdir:
            path = os.path.join(tdir, "creds.yaml")
            with open(path, "w") as fh:
                yaml.safe_dump(doc, fh)
            loaded = ConfigurationLoader([]).load_configuration_from_file(path, key=key)
        self.assertEqual(loaded, {"a": 1})
        return


class TestMYT331SourceListWhitespace(unittest.TestCase):

    def test_remote_sources_after_semicolon_space_keep_their_scheme(self):
        result = split_and_normalize_source_list("/etc/cfg; https://cfg.example.com/base; dir://~/x")
        self.assertEqual(result, [os.path.abspath("/etc/cfg"), "https://cfg.example.com/base", "dir://~/x"])
        return

    def test_empty_items_are_dropped(self):
        result = split_and_normalize_source_list("https://a.example.com/c;; ")
        self.assertEqual(result, ["https://a.example.com/c"])
        return


class TestMYT333SchemaCollectionCoercion(unittest.TestCase):

    def test_scalar_dns_values_rejected(self):
        with self.assertRaises(ConfigurationError):
            load_cloud_dns_records_block(data=[{"name": "a.example.com", "record_type": "A", "values": "10.1.2.3"}])
        return

    def test_scalar_source_cidrs_rejected(self):
        networks = load_cloud_networks_block(data=[{"name": "n1", "cidr": "10.0.0.0/16", "region": "r"}])
        with self.assertRaises(ConfigurationError):
            load_cloud_security_groups_block(data=[{
                "name": "sg", "network": "n1",
                "ingress_rules": [{"protocol": "tcp", "from_port": 22, "to_port": 22, "source_cidrs": "10.0.0.0/8"}],
            }], networks=networks)
        return

    def test_mapping_tags_keep_their_values(self):
        nets = load_cloud_networks_block(data=[{"name": "n1", "cidr": "10.0.0.0/16", "region": "r",
                                                 "tags": {"env": "ci", "owner": "qa"}}])
        self.assertEqual(nets[0].tags, [{"env": "ci"}, {"owner": "qa"}])
        return

    def test_scalar_tags_rejected(self):
        with self.assertRaises(ConfigurationError):
            load_cloud_networks_block(data=[{"name": "n1", "cidr": "10.0.0.0/16", "region": "r", "tags": "env"}])
        return

    def test_scalar_job_command_and_list_env_rejected(self):
        with self.assertRaises(ConfigurationError):
            load_workload_jobs_block(data=[{"name": "j", "venue": "v", "image": "img", "command": "python train.py"}])
        with self.assertRaises(ConfigurationError):
            load_workload_jobs_block(data=[{"name": "j", "venue": "v", "image": "img",
                                            "env": [{"name": "A", "value": "b"}]}])
        return


class _StatusHandler(http.server.BaseHTTPRequestHandler):
    status = 500

    def do_GET(self):
        status = self.status
        body = b"boom"
        if self.path.endswith("/creds.yaml") and status == 200:
            body = b"fresh: true\n"
        elif status == 200:
            status = 404
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)
        return

    def log_message(self, *args):
        return


class TestMYT334SourceFailureIsNotNotFound(unittest.TestCase):

    def setUp(self):
        self.handler = type("_Handler", (_StatusHandler,), {"status": 500})
        self.server = http.server.HTTPServer(("127.0.0.1", 0), self.handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/cfg"
        self.tdir = tempfile.TemporaryDirectory()
        with open(os.path.join(self.tdir.name, "creds.yaml"), "w") as fh:
            fh.write("stale: true\n")
        return

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tdir.cleanup()
        return

    def test_http_500_does_not_fall_through_to_stale_fallback(self):
        loader = ConfigurationLoader([self.url, self.tdir.name])
        with self.assertRaises(ConfigurationError) as ctx:
            loader.load_configuration_by_name("creds")
        self.assertIn(self.url, str(ctx.exception))
        return

    def test_http_500_falls_through_when_fallback_allowed(self):
        loader = ConfigurationLoader([self.url, self.tdir.name], allow_fallback=True)
        with self.assertLogs(level="WARNING") as logs:
            _, info = loader.load_configuration_by_name("creds")
        self.assertEqual(info, {"stale": True})
        self.assertIn(self.url, logs.output[0])
        return

    def test_http_404_is_not_found(self):
        self.handler.status = 200
        loader = ConfigurationLoader([self.url, self.tdir.name])
        _, info = loader.load_configuration_by_name("creds")
        self.assertEqual(info, {"fresh": True})
        with self.assertRaises(ConfigurationError):
            ConfigurationLoader([self.url]).load_configuration_by_name("missing")
        return

    def test_mongo_connection_error_is_not_reported_as_not_found(self):
        src = MongoDBSource.parse("mongodb://db.example.com/automation/configs")
        with mock.patch("pymongo.MongoClient", side_effect=RuntimeError("connection refused")):
            with self.assertRaises(RuntimeError):
                src.try_load_configuration("creds", {"db.example.com": ("u", "p")})
        return

    def test_mongo_without_credential_fails_early(self):
        src = MongoDBSource.parse("mongodb://db.example.com/automation/configs")
        with self.assertRaises(ConfigurationError):
            src.try_load_configuration("creds", None)
        return


class TestMYT335UriRegexes(unittest.TestCase):

    def test_mongo_source_collection_with_underscore(self):
        src = MongoDBSource.parse("mongodb://db.example.com/automation/landscape_configs")
        self.assertEqual(src.collection, "landscape_configs")
        return

    def test_mongo_source_with_port(self):
        src = MongoDBSource.parse("mongodb://db.example.com:27017/automation/configs")
        self.assertIsNotNone(src)
        self.assertEqual(src.port, 27017)
        return

    def test_mongo_source_with_trailing_garbage_is_rejected(self):
        self.assertIsNone(MongoDBSource.parse("mongodb://db.example.com/automation/configs/extra"))
        return

    def test_couch_source_database_with_underscore(self):
        src = CouchDBSource.parse("couchdb://https+couch.example.com:6984/automation_configs")
        self.assertEqual(src.database, "automation_configs")
        self.assertEqual(src.port, 6984)
        return

    def test_mongo_synchronizer_database_with_underscore(self):
        sync = MongoDbConfigSynchronizer.parse("mongodb://db.example.com/automation_configs")
        self.assertEqual(sync._database, "automation_configs")
        return

    def test_github_repo_with_underscore(self):
        self.assertIsNotNone(GithubConfigSynchronizer.parse("github://acme/config_repo/base"))
        return


COUCHDB_DB_NAME = r"^[a-z][a-z0-9_$()+/-]*$"   # https://docs.couchdb.org/en/stable/api/database/common.html


class _FakeCouchDatabase:
    store = {}
    urls = []

    def __init__(self, url):
        _FakeCouchDatabase.urls.append(url)
        self.url = url
        self.resource = mock.Mock()
        return

    def get(self, doc_id):
        doc = _FakeCouchDatabase.store.get((self.url, doc_id))
        return None if doc is None else dict(doc)

    def save(self, doc):
        import couchdb
        key = (self.url, doc["_id"])
        existing = _FakeCouchDatabase.store.get(key)
        if existing is not None and doc.get("_rev") != existing["_rev"]:
            raise couchdb.http.ResourceConflict(("conflict", "Document update conflict."))
        rev = 1 if existing is None else existing["_rev"] + 1
        stored = dict(doc)
        stored["_rev"] = rev
        _FakeCouchDatabase.store[key] = stored
        return doc["_id"], rev


class TestMYT550CouchDatabaseName(unittest.TestCase):

    def test_database_name_is_legal_for_couchdb(self):
        _FakeCouchDatabase.urls = []
        sync = CouchDbConfigSynchronizer.parse("couchdb://https+couch.example.com/configs")
        with mock.patch("couchdb.Database", _FakeCouchDatabase):
            sync._publish_configuration("Azure", "alice", "landscapes", "lab", "yaml", {"a": 1}, credentials=None)
        dbname = _FakeCouchDatabase.urls[-1].rsplit("/", 1)[-1]
        self.assertRegex(dbname, COUCHDB_DB_NAME)
        self.assertEqual(dbname, "configs-azure")
        return

    def test_illegal_venue_raises(self):
        sync = CouchDbConfigSynchronizer.parse("couchdb://https+couch.example.com/configs")
        with mock.patch("couchdb.Database", _FakeCouchDatabase):
            with self.assertRaises(ConfigurationError):
                sync._publish_configuration("lab=1", "alice", "landscapes", "lab", "yaml", {"a": 1}, credentials=None)
        return


class _FakeMongoCollection:

    def __init__(self):
        self.docs = {}
        return

    def insert_one(self, doc):
        from pymongo.errors import DuplicateKeyError
        if doc["_id"] in self.docs:
            raise DuplicateKeyError(f"E11000 duplicate key error _id: {doc['_id']!r}")
        self.docs[doc["_id"]] = dict(doc)
        return

    def replace_one(self, flt, doc, upsert=False):
        if flt["_id"] in self.docs or upsert:
            self.docs[flt["_id"]] = dict(doc)
        return

    def find_one(self, flt):
        doc = self.docs.get(flt["_id"])
        return None if doc is None else dict(doc)


class _FakeMongoClient:
    collections = {}

    def __init__(self, *args, **kwargs):
        return

    def __getitem__(self, dbname):

        class _Db:
            def __getitem__(self, cname):
                return _FakeMongoClient.collections.setdefault((dbname, cname), _FakeMongoCollection())
        return _Db()

    def close(self):
        return


class TestMYT551Republish(unittest.TestCase):

    def test_mongo_republish_updates_document(self):
        _FakeMongoClient.collections = {}
        sync = MongoDbConfigSynchronizer.parse("mongodb://db.example.com/configs")
        creds = {"db.example.com": ("u", "p")}
        with mock.patch("pymongo.MongoClient", _FakeMongoClient):
            sync._publish_configuration("venue1", "alice", "landscapes", "lab", "yaml", {"v": 1}, credentials=creds)
            sync._publish_configuration("venue1", "alice", "landscapes", "lab", "yaml", {"v": 2}, credentials=creds)
            fmt, info = sync._retrieve_configuration("venue1", "alice", "landscapes", "lab", credentials=creds)
        self.assertEqual(info, {"v": 2})
        return

    def test_couch_republish_updates_document(self):
        _FakeCouchDatabase.store = {}
        sync = CouchDbConfigSynchronizer.parse("couchdb://https+couch.example.com/configs")
        with mock.patch("couchdb.Database", _FakeCouchDatabase):
            sync._publish_configuration("azure", "alice", "landscapes", "lab", "yaml", {"v": 1}, credentials=None)
            sync._publish_configuration("azure", "alice", "landscapes", "lab", "yaml", {"v": 2}, credentials=None)
            fmt, info = sync._retrieve_configuration("azure", "alice", "landscapes", "lab", credentials=None)
        self.assertEqual(info, {"v": 2})
        return


@unittest.skipIf(os.name != "posix", "POSIX permission bits")
class TestMYT210SyncedFilePermissions(unittest.TestCase):

    def test_retrieved_credentials_are_private(self):
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as tdir:
                remote = os.path.join(tdir, "remote")
                os.makedirs(os.path.join(remote, "venue1", "alice", "credentials"))
                src = os.path.join(remote, "venue1", "alice", "credentials", "lab.yaml")
                with open(src, "w") as fh:
                    fh.write("credentials: [{identifier: x, password: p}]\n")
                os.chmod(src, 0o600)
                local = os.path.join(tdir, "local")
                sync = DirectoryConfigSynchronizer(remote, local)
                self.assertEqual(sync.try_retrieve(local, "venue1", "alice", "lab"), [])
                got = os.path.join(local, "credentials", "lab.yaml")
                self.assertEqual(stat.S_IMODE(os.stat(got).st_mode) & 0o077, 0)
                self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(got)).st_mode) & 0o077, 0)
        finally:
            os.umask(old)
        return

    def test_published_credentials_are_private(self):
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as tdir:
                remote = os.path.join(tdir, "remote")
                sync = DirectoryConfigSynchronizer(remote, tdir)
                sync._publish_configuration("venue1", "alice", "credentials", "lab", "yaml", {"encrypted_content": "x"})
                sync._publish_configuration("venue1", "alice", "landscapes", "lab", "yaml", {"a": 1})
                cred_file = os.path.join(remote, "venue1", "alice", "credentials", "lab.yaml")
                land_file = os.path.join(remote, "venue1", "alice", "landscapes", "lab.yaml")
                self.assertEqual(stat.S_IMODE(os.stat(cred_file).st_mode) & 0o077, 0)
                self.assertEqual(stat.S_IMODE(os.stat(land_file).st_mode), 0o644)
        finally:
            os.umask(old)
        return


class TestMYT294PlaintextCredentialsNotPublishedByDefault(unittest.TestCase):

    def _make_local(self, tdir: str, credentials_body: str) -> str:
        local = os.path.join(tdir, "local")
        for cls_name, body in (("landscapes", "a: 1\n"), ("credentials", credentials_body)):
            os.makedirs(os.path.join(local, cls_name))
            with open(os.path.join(local, cls_name, "lab.yaml"), "w") as fh:
                fh.write(body)
        return local

    def test_plaintext_credentials_are_not_published(self):
        with tempfile.TemporaryDirectory() as tdir:
            local = self._make_local(tdir, "credentials: [{identifier: x, password: hunter2}]\n")
            remote = os.path.join(tdir, "remote")
            errors = DirectoryConfigSynchronizer(remote, local).try_publish(local, "venue1", "alice", "lab")
            self.assertFalse(os.path.exists(os.path.join(remote, "venue1", "alice", "credentials", "lab.yaml")))
            self.assertTrue(os.path.exists(os.path.join(remote, "venue1", "alice", "landscapes", "lab.yaml")))
            self.assertEqual(len(errors), 1)
            self.assertIn("allow_plaintext_credentials", errors[0])
            self.assertNotIn("hunter2", errors[0])
        return

    def test_plaintext_credentials_published_when_allowed(self):
        with tempfile.TemporaryDirectory() as tdir:
            local = self._make_local(tdir, "credentials: [{identifier: x, password: hunter2}]\n")
            remote = os.path.join(tdir, "remote")
            errors = DirectoryConfigSynchronizer(remote, local).try_publish(local, "venue1", "alice", "lab",
                                                                            allow_plaintext_credentials=True)
            self.assertEqual(errors, [])
            self.assertTrue(os.path.exists(os.path.join(remote, "venue1", "alice", "credentials", "lab.yaml")))
        return

    def test_encrypted_credentials_are_published(self):
        doc = create_encrypted_configuration(None, "credentials: []\n", format="yaml", keyphrase="publish-phrase")
        with tempfile.TemporaryDirectory() as tdir:
            local = self._make_local(tdir, yaml.safe_dump(doc))
            remote = os.path.join(tdir, "remote")
            errors = DirectoryConfigSynchronizer(remote, local).try_publish(local, "venue1", "alice", "lab")
            self.assertEqual(errors, [])
            self.assertTrue(os.path.exists(os.path.join(remote, "venue1", "alice", "credentials", "lab.yaml")))
        return


class TestMYT680FormatValidatedBeforeWrite(unittest.TestCase):

    def test_unknown_format_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as tdir:
            sync = DirectoryConfigSynchronizer(os.path.join(tdir, "remote"), tdir)
            with self.assertRaises(ValueError):
                sync._save_local_config(tdir, "v", "u", "landscapes", "x", "exe", {"a": 1})
            self.assertFalse(os.path.exists(os.path.join(tdir, "landscapes")))
        return

    def test_name_with_path_separator_is_rejected(self):
        with tempfile.TemporaryDirectory() as tdir:
            store = os.path.join(tdir, "store")
            sync = DirectoryConfigSynchronizer(os.path.join(tdir, "remote"), store)
            for bad_name in ("../escape", "..\\escape", ".."):
                with self.assertRaises(ValueError):
                    sync._save_local_config(store, "v", "u", "landscapes", bad_name, "yaml", {"a": 1})
            self.assertEqual(os.listdir(tdir), [])
        return


class TestMYT660SecurityGroupRuleValidation(unittest.TestCase):

    def _load(self, rule):
        networks = load_cloud_networks_block(data=[{"name": "n1", "cidr": "10.0.0.0/16", "region": "r"}])
        return load_cloud_security_groups_block(data=[{"name": "sg", "network": "n1", "ingress_rules": [rule]}],
                                                networks=networks)

    def test_out_of_range_ports_rejected(self):
        with self.assertRaises(ConfigurationError):
            self._load({"protocol": "tcp", "from_port": 99999, "to_port": -5, "source_cidrs": ["10.0.0.0/8"]})
        return

    def test_reversed_port_range_rejected(self):
        with self.assertRaises(ConfigurationError):
            self._load({"protocol": "tcp", "from_port": 443, "to_port": 80, "source_cidrs": ["10.0.0.0/8"]})
        return

    def test_invalid_cidr_rejected(self):
        with self.assertRaises(ConfigurationError):
            self._load({"protocol": "tcp", "from_port": 22, "to_port": 22, "source_cidrs": ["not-a-cidr"]})
        return

    def test_yaml_int_all_protocol_accepted(self):
        rules = self._load({"protocol": -1, "from_port": -1, "to_port": -1, "source_cidrs": ["10.0.0.0/8"]})
        self.assertEqual(rules[0].ingress_rules[0].protocol, "-1")
        return


class TestMYT706RegistryLoadersStandalone(unittest.TestCase):

    def test_registry_subnets_loader_accepts_valid_block(self):
        result = TOP_LEVEL_SCHEMA_LOADERS["subnets"](data=[{"name": "s1", "network": "n1", "cidr": "10.0.1.0/24", "zone": "z"}])
        self.assertEqual(len(result), 1)
        return

    def test_explicit_empty_reference_list_is_still_checked(self):
        with self.assertRaises(ConfigurationError):
            TOP_LEVEL_SCHEMA_LOADERS["subnets"](data=[{"name": "s1", "network": "n1", "cidr": "10.0.1.0/24", "zone": "z"}],
                                                networks=[])
        with self.assertRaises(ConfigurationError):
            load_cloud_load_balancers_block(data=[{"name": "lb", "scheme": "internal", "subnet": "s1", "targets": ["i1"]}],
                                            subnets=None, instances=[])
        return


class TestMYT707EmptyYamlFile(unittest.TestCase):

    def test_empty_yaml_file_loads_as_empty_mapping(self):
        with tempfile.TemporaryDirectory() as tdir:
            path = os.path.join(tdir, "empty.yaml")
            with open(path, "w") as fh:
                fh.write("# only a comment\n")
            self.assertEqual(ConfigurationLoader([]).load_configuration_from_file(path), {})
        return

    def test_empty_yaml_over_http_loads_as_empty_mapping(self):
        src = httpsource.HttpSource.parse("https://cfg.example/base")
        with mock.patch.object(httpsource.requests, "get", return_value=mock.Mock(status_code=200, content=b"")):
            fmt, info = src.try_load_configuration("x")
        self.assertEqual(info, {})
        return


class TestMYT708DirectoryNamedLikeScheme(unittest.TestCase):

    def test_relative_directories_starting_with_scheme_words(self):
        for name in ("httpconfigs", "http-cache/configs", "couchdb_local", "mongodb_dump"):
            loader = ConfigurationLoader([name])
            self.assertEqual(type(loader.sources[0]).__name__, "DirectorySource", name)
        return


class TestMYT709VerifyCertificatePropagates(unittest.TestCase):

    def test_http_source_honours_verify_certificate(self):
        seen = {}

        def fake_get(url, **kwargs):
            seen.update(kwargs)
            return mock.Mock(status_code=404)

        loader = ConfigurationLoader(["https://internal-selfsigned.example/cfg"], verify_certificate=False)
        with mock.patch.object(httpsource.requests, "get", side_effect=fake_get):
            loader.sources[0].try_load_configuration("x")
        self.assertIs(seen.get("verify"), False)

        seen.clear()
        loader = ConfigurationLoader(["https://internal.example/cfg"])
        with mock.patch.object(httpsource.requests, "get", side_effect=fake_get):
            loader.sources[0].try_load_configuration("x")
        self.assertIs(seen.get("verify"), True)
        return

    def test_couch_source_honours_verify_certificate(self):
        fake_db = mock.Mock()
        fake_db.get.return_value = None
        loader = ConfigurationLoader(["couchdb://https+couch.example.com/configs"], verify_certificate=False)
        with mock.patch("couchdb.Database", return_value=fake_db):
            self.assertEqual(loader.sources[0].try_load_configuration("x", None), (None, None))
        fake_db.resource.session.disable_ssl_verification.assert_called_once_with()
        return


class TestMYT710RequestTimeouts(unittest.TestCase):

    def test_http_source_passes_timeout(self):
        seen = {}

        def fake_get(url, **kwargs):
            seen.update(kwargs)
            return mock.Mock(status_code=404)

        src = httpsource.HttpSource.parse("https://cfg.example/base")
        with mock.patch.object(httpsource.requests, "get", side_effect=fake_get):
            src.try_load_configuration("x")
        self.assertIsNotNone(seen.get("timeout"))
        return

    def test_github_retrieve_passes_timeout(self):
        seen = {}

        def fake_get(url, **kwargs):
            seen.update(kwargs)
            return mock.Mock(status_code=404)

        sync = GithubConfigSynchronizer.parse("github://acme/configs/base", timeout=(3, 7))
        with mock.patch.object(githubconfigsynchronizer.requests, "get", side_effect=fake_get):
            sync._retrieve_configuration("v", "u", "landscapes", "lab", credentials={"acme": ("u", "t")})
        self.assertEqual(seen.get("timeout"), (3, 7))
        return

    def test_every_github_request_passes_timeout(self):
        source_file = githubconfigsynchronizer.__file__
        with open(source_file) as fh:
            source = fh.read()
        calls = re.findall(r"requests\.(?:get|post|patch)\([^\n]*\)", source)
        self.assertEqual(len(calls), 8)
        for call in calls:
            self.assertIn("timeout=self._timeout", call)
        return


class TestMYT711PublishYml(unittest.TestCase):

    def test_yml_configuration_is_published(self):
        with tempfile.TemporaryDirectory() as tdir:
            local = os.path.join(tdir, "local")
            os.makedirs(os.path.join(local, "landscapes"))
            with open(os.path.join(local, "landscapes", "onlyyml.yml"), "w") as fh:
                fh.write("a: 1\n")
            remote = os.path.join(tdir, "remote")
            DirectoryConfigSynchronizer(remote, local).try_publish(local, "venue1", "alice", "onlyyml")
            published = os.listdir(os.path.join(remote, "venue1", "alice", "landscapes")) \
                if os.path.isdir(os.path.join(remote, "venue1", "alice", "landscapes")) else []
            self.assertEqual(len(published), 1)
        return

    def test_github_retrieve_finds_yml(self):
        seen_urls = []

        def fake_get(url, **kwargs):
            seen_urls.append(url)
            if url.split("?")[0].endswith("/landscapes/lab.yml"):
                import base64
                body = {"type": "file", "encoding": "base64", "content": base64.b64encode(b"a: 1\n").decode("ascii")}
                return mock.Mock(status_code=200, json=mock.Mock(return_value=body))
            return mock.Mock(status_code=404)

        sync = GithubConfigSynchronizer.parse("github://acme/configs/base")
        with mock.patch.object(githubconfigsynchronizer.requests, "get", side_effect=fake_get):
            fmt, info = sync._retrieve_configuration("v", "u", "landscapes", "lab", credentials={"acme": ("u", "t")})
        self.assertEqual((fmt, info), ("yaml", {"a": 1}))
        self.assertEqual([url.split("?")[0].rsplit("/", 1)[-1] for url in seen_urls], ["lab.yaml", "lab.yml"])
        return

    def test_nothing_found_is_reported(self):
        with tempfile.TemporaryDirectory() as tdir:
            local = os.path.join(tdir, "local")
            errors = DirectoryConfigSynchronizer(os.path.join(tdir, "remote"), local).try_publish(local, "venue1", "alice", "nothing")
            self.assertEqual(len(errors), 1)
            self.assertIn("'nothing'", errors[0])
        return


class TestMYT712DirSchemeStorageUri(unittest.TestCase):

    def test_dir_scheme_storage_uri_publishes_to_real_directory(self):
        with tempfile.TemporaryDirectory() as tdir:
            store = os.path.join(tdir, "store")
            cwd = os.getcwd()
            os.chdir(tdir)
            try:
                sync = DirectoryConfigSynchronizer(f"dir://{store}", tdir)
                sync._publish_configuration("venue1", "alice", "landscapes", "lab", "yaml", {"a": 1})
            finally:
                os.chdir(cwd)
            self.assertTrue(os.path.exists(os.path.join(store, "venue1", "alice", "landscapes", "lab.yaml")))
            self.assertFalse(os.path.exists(os.path.join(tdir, "dir:")))
        return

    def test_parse_accepts_dir_scheme(self):
        sync = DirectoryConfigSynchronizer.parse("dir:///srv/configs")
        self.assertIsNotNone(sync)
        self.assertIsNone(DirectoryConfigSynchronizer.parse("https://srv/configs"))
        return


if __name__ == "__main__":
    unittest.main()
