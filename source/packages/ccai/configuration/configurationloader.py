"""
.. module:: configurationloader
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that implements configuration loading from various sources.

.. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, List, Optional, Tuple, Union

import logging
import os
import json
import yaml

from ccai.errors.exceptions import ConfigurationError, SemanticError

from ccai.configuration.defaultvalues import DEFAULT_REQUEST_TIMEOUT
from ccai.configuration.sources.configurationsourcebase import ConfigurationSourceBase, ConfigurationSourceError
from ccai.configuration.sources.couchdbsource import CouchDBSource
from ccai.configuration.sources.directorysource import DirectorySource
from ccai.configuration.sources.mongodbsource import MongoDBSource
from ccai.configuration.sources.httpsource import HttpSource
from ccai.configuration.configurationformat import ConfigurationFormat
from ccai.configuration.cryptography import decrypt_configuration_document
from ccai.configuration.schemas.vpnconfigschema import VPNBlock, load_vpn_block
from ccai.configuration.schemas.cloudprovisioningconfigschema import (
    load_cloud_accelerators_block,
    load_cloud_buckets_block,
    load_cloud_dns_records_block,
    load_cloud_images_block,
    load_cloud_instances_block,
    load_cloud_keypairs_block,
    load_cloud_load_balancers_block,
    load_cloud_networks_block,
    load_cloud_security_groups_block,
    load_cloud_shared_filesystems_block,
    load_cloud_subnets_block,
    load_cloud_volumes_block,
)
from ccai.configuration.schemas.workloadprovisioningconfigschema import (
    load_workload_clusters_block,
    load_workload_jobs_block,
    load_workload_services_block,
    load_workload_venues_block,
)


logger = logging.getLogger()


# Registry of top-level configuration keys mapped to (loader_callable, label).
# Other ccai packages compose into this registry rather than carrying
# their own copy of the schema -- see §8 commitment #4 in
# IMPLEMENTATION-PLAN.md ("one spec, two read paths: typed object + dict").
TOP_LEVEL_SCHEMA_LOADERS = {
    "vpn": load_vpn_block,
    "networks": load_cloud_networks_block,
    "subnets": load_cloud_subnets_block,
    "security_groups": load_cloud_security_groups_block,
    "keypairs": load_cloud_keypairs_block,
    "images": load_cloud_images_block,
    "instances": load_cloud_instances_block,
    "volumes": load_cloud_volumes_block,
    "buckets": load_cloud_buckets_block,
    "load_balancers": load_cloud_load_balancers_block,
    "dns_records": load_cloud_dns_records_block,
    "accelerators": load_cloud_accelerators_block,
    "shared_filesystems": load_cloud_shared_filesystems_block,
    "workload_venues": load_workload_venues_block,
    "workload_clusters": load_workload_clusters_block,
    "workload_jobs": load_workload_jobs_block,
    "workload_services": load_workload_services_block,
}


class ConfigurationLoader:
    """
        The :class:`ConfigurationLoader` provides configuration loading from multiple references and
        source classes.
    """

    def __init__(self, source_uris: List[str], credentials: Optional[Dict[str, Tuple[str, str]]] = None, verify_certificate: bool = True,
                 *, allow_fallback: bool = False, timeout: Union[float, Tuple[float, float]] = DEFAULT_REQUEST_TIMEOUT):
        """
            Constructs a new :class:`ConfigurationLoader`.

            :param source_uris: List of configuration source URIs.
            :param credentials: Optional mapping of host names to credentials.
            :param verify_certificate: ``True`` to verify HTTPS certificates.
            :param allow_fallback: When ``False`` (the default) a remote source that fails (a server error, an
                                   unreachable host) raises a :class:`ConfigurationError`.  When ``True`` the failure
                                   is logged and the search continues with the next source.  A configuration that
                                   is simply not found always moves on to the next source.
            :param timeout: The ``(connect, read)`` timeout in seconds for requests to HTTP sources.
        """
        self._source_uris = [uri.strip() for uri in source_uris]
        self._credentials = credentials
        self._verify_certificate = verify_certificate
        self._allow_fallback = allow_fallback
        self._timeout = timeout

        self._sources: List[ConfigurationSourceBase] = []
        self._initialize()
        return


    @property
    def source_uris(self) -> List[str]:
        """
            List of source URIs to search for configurations.
        """
        return self._source_uris


    @property
    def sources(self) -> List[ConfigurationSourceBase]:
        """
            List of parsed configuration source objects.
        """
        return self._sources


    def load_configuration_from_file(self, config_file: str, key: Optional[str] = None, keyphrase: Optional[str] = None) -> dict:
        """
            Loads a configuration directly from a file.

            :param config_name: The path to the configuration file to load.
            :param key: An optional key to use for encrypted configurations.
            :param keyphrase: An optional phrase to use for generating the decryption key.

            :returns: A deep dictionary containing the configuration that was loaded.
        """

        if key is not None and keyphrase is not None:
            errmsg = "The 'load_configuration' method should be called with either 'key' or 'keyphrase' but not both."
            raise SemanticError(errmsg)

        config_info = None

        _, fileext = os.path.splitext(config_file)

        if fileext in [".yaml", ".yml"]:
            with open(config_file, 'r') as cf:
                config_info = yaml.safe_load(cf)
                if config_info is None: # An empty (or comment only) file is an empty configuration
                    config_info = {}
        elif fileext == ".json":
            with open(config_file, 'r') as cf:
                config_info = json.load(cf)
        else:
            errmsg = f"Un-supported configuration file extension '{fileext}' for file '{config_file}'."
            raise ConfigurationError(errmsg)

        config_info = self._decrypt_if_encrypted(config_info, key=key, keyphrase=keyphrase)

        return config_info


    def load_configuration_by_name(self, config_name: str, key: Optional[str] = None, keyphrase: Optional[str] = None) -> Tuple[str, dict]:
        """
            Searches a list of sources to locate a configuration by name and then loads the configuration.

            :param config_name: The name of the configuration to load.
            :param key: An optional key to use for encrypted configurations.
            :param keyphrase: An optional phrase to use for generating the decryption key.

            :returns: A tuple with the uri used to locate the configuration and the configuration found
        """
        
        if key is not None and keyphrase is not None:
            errmsg = "The 'load_configuration' method should be called with either 'key' or 'keyphrase' but not both."
            raise SemanticError(errmsg)

        config_info = None
        config_format = None
        config_uri = None

        for src in self._sources:
            try:
                config_format, config_info = src.try_load_configuration(config_name, self._credentials)
            except ConfigurationSourceError as srcerr:
                # The caller decides whether a failing source may be skipped (allow_fallback), by default
                # a source that cannot answer ends the search instead of silently using a later source.
                if not self._allow_fallback:
                    errmsg_list = [
                        f"Configuration source failed while loading configuration name='{config_name}'.",
                        f"    SOURCE: {src.uri}",
                        f"    ERROR: {srcerr}",
                        "Pass 'allow_fallback=True' to the ConfigurationLoader to continue with the next source instead.",
                    ]
                    errmsg = os.linesep.join(errmsg_list)
                    raise ConfigurationError(errmsg) from srcerr

                logger.warning("Configuration source uri=%r failed, trying the next source (allow_fallback=True). error=%s",
                               src.uri, srcerr)
                config_info = None
                continue

            if config_info is not None:
                config_uri = f"{src.uri}/{config_name}"
                break

        if config_info is None:
            errmsg_list = [
                f"Unable to locate configuration name='{config_name}'",
                "CHECKED SOURCES:"
            ]

            for uri in self.source_uris:
                errmsg_list.append(f"    {uri}")

            errmsg = os.linesep.join(errmsg_list)
            raise ConfigurationError(errmsg)

        config_info = self._decrypt_if_encrypted(config_info, key=key, keyphrase=keyphrase)

        return config_uri, config_info


    def load_vpn_block_from_config(self, config_info: dict) -> VPNBlock:
        """
            Extracts and validates the top-level ``vpn:`` block from an
            already-loaded configuration dict.

            :param config_info: A parsed configuration dict (the same shape
                returned by ``load_configuration_from_file`` or
                ``load_configuration_by_name``).

            :returns: A typed :class:`VPNBlock`. When the dict has no
                ``vpn:`` key, the returned block has
                ``default_plane=AddressPlane.PUBLIC`` and an empty
                providers list.
            :raises: ConfigurationError when the ``vpn:`` block is present
                but malformed.
        """
        vpn_data = None
        if config_info is not None and "vpn" in config_info:
            vpn_data = config_info["vpn"]

        rtnval = load_vpn_block(data=vpn_data)
        return rtnval


    def _decrypt_if_encrypted(self, config_info: dict, key: Optional[str] = None, keyphrase: Optional[str] = None) -> dict:
        """
            Decrypts a configuration document when it is an encrypted configuration (version 1.0 or 2.0),
            otherwise returns it unchanged.  The key of a version 2.0 document is derived per document from
            the keyphrase and the salt stored in the document.

            :param config_info: The configuration document that was loaded.
            :param key: An optional key to use for version 1.0 encrypted configurations.
            :param keyphrase: An optional phrase to use for deriving the decryption key.

            :returns: The decrypted configuration or ``config_info``.
        """

        if isinstance(config_info, dict) and "encrypted_content" in config_info:

            config_format = None
            if "format" in config_info:
                config_format = config_info["format"]

            plain_content = decrypt_configuration_document(config_info, key=key, keyphrase=keyphrase)

            if config_format == ConfigurationFormat.YAML:
                config_info = yaml.safe_load(plain_content)
                if config_info is None:
                    config_info = {}
            elif config_format == ConfigurationFormat.JSON:
                config_info = json.loads(plain_content)
            else:
                errmsg = "UnExpected error parsing decrypted configuration content.  Un-supported format."
                raise ConfigurationError(errmsg)

        return config_info

    def _initialize(self):

        for uri in self._source_uris:
            if uri.startswith(f"{CouchDBSource.scheme}://"):
                src = CouchDBSource.parse(uri, verify_certificate=self._verify_certificate)

                if src is None:
                    errmsg = f"CouchDBSource encountered an error parsing configuration source uri='{uri}'"
                    raise ConfigurationError(errmsg)

                self._sources.append(src)

            elif uri.startswith(f"{MongoDBSource.scheme}://"):
                src = MongoDBSource.parse(uri, verify_certificate=self._verify_certificate)
                
                if src is None:
                    errmsg = f"MongoDBSource encountered an error parsing configuration source uri='{uri}'"
                    raise ConfigurationError(errmsg)
                
                self._sources.append(src)

            elif uri.startswith(f"{HttpSource.scheme}://") or uri.startswith(f"{HttpSource.secure_scheme}://"):
                src = HttpSource.parse(uri, verify_certificate=self._verify_certificate, timeout=self._timeout)
                
                if src is None:
                    errmsg = f"HttpSource encountered an error parsing configuration source uri='{uri}'"
                    raise ConfigurationError(errmsg)
                
                self._sources.append(src)

            else:
                src = DirectorySource.parse(uri)
                
                if src is None:
                    errmsg = f"DirectorySource encountered an error parsing configuration source uri='{uri}'"
                    raise ConfigurationError(errmsg)

                self._sources.append(src)

        return