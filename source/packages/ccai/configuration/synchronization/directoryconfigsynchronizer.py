

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Optional, Tuple, Union

import json
import os
import re
import yaml

from ccai.configuration.synchronization.configsynchronizerbase import (
    ConfigSynchronizerBase,
    PRIVATE_CONFIG_CLASSES,
    ensure_config_directory,
    validate_config_file_parts,
    write_config_file
)

class DirectoryConfigSynchronizer(ConfigSynchronizerBase):
    """
        A directory configuration synchronizer.
    """

    scheme = "dir"
    parse_exp = re.compile(r"dir://(?P<directory>[\s\S]+)")

    def __init__(self, storage_uri: str, local_store: str):
        """
            Initializes a directory based configuration synchronizer.

            :param storage_uri: Base directory URI for configurations, a path or a ``dir://`` URI.
            :param local_store: Local directory used for sync operations.
        """
        super().__init__(storage_uri)

        # The storage directory, with a 'dir://' scheme removed and '~' and variables expanded.
        storage_dir = storage_uri
        mobj = self.parse_exp.match(storage_uri)
        if mobj is not None:
            storage_dir = mobj.group("directory")
        self._storage_dir = os.path.abspath(os.path.expandvars(os.path.expanduser(storage_dir)))
        return

    @classmethod
    def parse(cls, uri: str, local_store: Optional[str] = None) -> Union[None, "DirectoryConfigSynchronizer"]:
        """
            Parses a directory synchronizer URI.

            :param uri: URI to parse, ``dir://<directory>``.
            :param local_store: Local directory used for sync operations.

            :returns: A :class:`DirectoryConfigSynchronizer` instance or ``None``.
        """

        rtnobj = None

        mobj = cls.parse_exp.match(uri)
        if mobj is not None:
            rtnobj = DirectoryConfigSynchronizer(uri, local_store)

        return rtnobj


    def _retrieve_configuration(self, venue: str, user: str, config_class: str, config_name: str, credentials=None) -> Union[Tuple[str, dict], Tuple[None, None]]:
        """
            Retrieve a configuration file from the directory store.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.

            :returns: Tuple of configuration format and configuration data or ``(None, None)``.
        """

        config_format = None
        config_info = None

        storage_dir = os.path.join(self._storage_dir, venue, user, config_class)
        if os.path.exists(storage_dir):

            config_cand = os.path.join(storage_dir, f"{config_name}.json")
            if os.path.exists(config_cand):
                with open(config_cand, 'r') as cf:
                    config_info = json.load(cf)
                    config_format = "json"

            # YAML wins over JSON, '.yaml' over '.yml'.
            for yaml_ext in ("yml", "yaml"):
                config_cand = os.path.join(storage_dir, f"{config_name}.{yaml_ext}")
                if os.path.exists(config_cand):
                    with open(config_cand, 'r') as cf:
                        config_info = yaml.safe_load(cf)
                        config_format = "yaml"

        return config_format, config_info


    def _publish_configuration(self, venue: str, user: str, config_class: str, config_name: str, config_format: str, config_info: str, credentials=None):
        """
            Publish a configuration file to the directory store.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.
            :param config_format: File format ``json`` or ``yaml``.
            :param config_info: Configuration data to persist.

            :raises: ValueError when the format or a path component is not valid; nothing is written then.
        """

        validate_config_file_parts(config_class, config_name, config_format)

        private = config_class in PRIVATE_CONFIG_CLASSES

        storage_dir = os.path.join(self._storage_dir, venue, user, config_class)
        ensure_config_directory(storage_dir, private)

        dest_file = os.path.join(storage_dir, f"{config_name}.{config_format}")
        write_config_file(dest_file, config_format, config_info, private)

        return
