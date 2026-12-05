    

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, List, Optional, Tuple, Union


from abc import abstractmethod, ABC

import os
import secrets

import json
import yaml


# The configuration classes that are published and retrieved, in order.
CONFIG_CLASSES = ("landscapes", "topologies", "runtimes", "credentials")

# The configuration class whose files and directories are created private to the owner.
PRIVATE_CONFIG_CLASSES = ("credentials",)

SUPPORTED_CONFIG_FORMATS = ("json", "yaml")


def validate_config_file_parts(config_class: str, config_name: str, config_format: str):
    """
        Validates the parts used to build a configuration file path before anything is written, so an unknown
        format or a name that would leave the class directory does not create or replace a file.

        :param config_class: Configuration class folder name.
        :param config_name: Name of the configuration.
        :param config_format: File format ``json`` or ``yaml``.

        :raises: ValueError when a part is not valid.
    """

    if config_format not in SUPPORTED_CONFIG_FORMATS:
        errmsg = f"Unknown configuration format config_format={config_format}"
        raise ValueError(errmsg)

    for part_name, part_value in (("config_class", config_class), ("config_name", config_name)):
        if not isinstance(part_value, str) or len(part_value) == 0 or part_value in (".", "..") or \
                "/" in part_value or "\\" in part_value or "\0" in part_value:
            errmsg = f"Invalid configuration path component {part_name}={part_value!r}."
            raise ValueError(errmsg)

    return


def ensure_config_directory(config_dir: str, private: bool):
    """
        Creates a configuration directory if it does not exist.  A private directory is created (or reset)
        with owner only permissions.

        :param config_dir: The directory to create.
        :param private: ``True`` for a directory that holds credentials.
    """

    if private:
        os.makedirs(config_dir, mode=0o700, exist_ok=True)
        os.chmod(config_dir, 0o700)
    else:
        os.makedirs(config_dir, exist_ok=True)

    return


def write_config_file(config_file: str, config_format: str, config_info, private: bool):
    """
        Writes a configuration file through a temporary file in the same directory that then replaces the
        destination, so a failed write never leaves a partial file.  A private file is created with owner
        only permissions.

        :param config_file: The destination file path.
        :param config_format: File format ``json`` or ``yaml``.
        :param config_info: Configuration data to persist.
        :param private: ``True`` for a file that holds credentials.
    """

    if config_format not in SUPPORTED_CONFIG_FORMATS:
        errmsg = f"Unknown configuration format config_format={config_format}"
        raise ValueError(errmsg)

    config_dir, config_filename = os.path.split(config_file)
    tmp_file = os.path.join(config_dir, f".{config_filename}.{secrets.token_hex(4)}.tmp")

    file_mode = 0o600 if private else 0o666

    tmp_fd = os.open(tmp_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, file_mode)
    try:
        with os.fdopen(tmp_fd, "w") as cf:
            if config_format == "json":
                json.dump(config_info, cf, indent=4)
            else:
                yaml.dump(config_info, cf, indent=4)
        os.replace(tmp_file, config_file)
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)

    return


class ConfigSynchronizerBase(ABC):

    def __init__(self, storage_uri: str):
        """
            Creates a configuration sychronizer.

            :param connection: A connection string that is used to connect to the remote store.
            :param local_store: The path to the local root configuration directory. 
        """
        self._storage_uri = storage_uri
        return
    
    @property
    def storage_uri(self):
        """
            The storage URI associated with this synchronizer instance.
        """
        return self._storage_uri
    
    def try_publish(self, local_store: str, venue: str, user: str, config_name: str, credentials: Optional[Dict[str, Tuple[str, str]]] = None,
                    *, allow_plaintext_credentials: bool = False) -> List[str]:

        """
            Attempts to publish a configuration to the remote store.

            :param local_store: Path to the local configuration root.
            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_name: Name of the configuration to publish.
            :param credentials: Optional mapping of host to credentials.
            :param allow_plaintext_credentials: A credentials configuration is only published when it is an encrypted
                                                configuration document, unless this is ``True``.  A plaintext one is
                                                not published and an error is returned for it.

            :returns: List of string error messages encountered during publish.  When no configuration class has
                      a configuration named ``config_name`` an error saying so is returned.
        """

        errors = []

        found_count = 0

        for config_class in CONFIG_CLASSES:
            try:
                config_format, config_info = self._load_local_config(local_store, config_class, config_name)
                if config_format is not None:
                    found_count += 1

                    if config_class in PRIVATE_CONFIG_CLASSES and not allow_plaintext_credentials and \
                            not (isinstance(config_info, dict) and "encrypted_content" in config_info):
                        errmsg = (f"The '{config_class}' configuration '{config_name}' was not published because it is not "
                                  "encrypted. Encrypt it, or pass 'allow_plaintext_credentials=True' to publish it in plaintext.")
                        errors.append(errmsg)
                        continue

                    self._publish_configuration(venue, user, config_class, config_name, config_format, config_info, credentials=credentials)
            except Exception as xcpt:
                errors.append(str(xcpt))

        if found_count == 0:
            errmsg = f"No configuration named '{config_name}' was found in any configuration class {list(CONFIG_CLASSES)} of local_store='{local_store}'."
            errors.append(errmsg)

        return errors
    

    def try_retrieve(self, local_store: str, venue: str, user: str, config_name: str, credentials: Optional[Dict[str, Tuple[str, str]]] = None) -> bool:

        """
            Attempts to retrieve a configuration from the remote store.

            :param local_store: Path to the local configuration root.
            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_name: Name of the configuration to retrieve.
            :param credentials: Optional mapping of host to credentials.

            :returns: List of string error messages encountered during retrieval.
        """

        errors = []

        try:
            config_format, config_info = self._retrieve_configuration(venue, user, "landscapes", config_name, credentials=credentials)
            if config_format is not None:
                self._save_local_config(local_store, venue, user, "landscapes", config_name, config_format, config_info)
        except Exception as xcpt:
            errors.append(str(xcpt))
        
        try:
            config_format, config_info = self._retrieve_configuration(venue, user, "topologies", config_name, credentials=credentials)
            if config_format is not None:
                self._save_local_config(local_store, venue, user, "topologies", config_name, config_format, config_info)
        except Exception as xcpt:
            errors.append(str(xcpt))
        
        try:
            config_format, config_info = self._retrieve_configuration(venue, user, "runtimes", config_name, credentials=credentials)
            if config_format is not None:
                self._save_local_config(local_store, venue, user, "runtimes", config_name, config_format, config_info)
        except Exception as xcpt:
            errors.append(str(xcpt))
        
        try:
            config_format, config_info = self._retrieve_configuration(venue, user, "credentials", config_name, credentials=credentials)
            if config_format is not None:
                self._save_local_config(local_store, venue, user, "credentials", config_name, config_format, config_info)
        except Exception as xcpt:
            errors.append(str(xcpt))

        return errors
    
    def _load_local_config(self, local_store, config_class: str, config_name: str) -> Union[Tuple[str, dict], Tuple[None, None]]:
        """
            Loads a configuration from the local store.

            :param local_store: Path to the local configuration root.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration to load.

            :returns: Tuple of configuration format and configuration data or ``(None, None)``.
        """

        config_format = None
        config_info = None

        yaml_file_cand = os.path.join(local_store, config_class, f"{config_name}.yaml")
        yml_file_cand = os.path.join(local_store, config_class, f"{config_name}.yml")
        json_file_cand = os.path.join(local_store, config_class, f"{config_name}.json")

        # Load YAML ('.yaml' then '.yml', the order DirectorySource uses) if present, else fall back to JSON.
        # (The prior version read an unbound config_file_found when no .yaml existed -> UnboundLocalError, and
        # gated the .json branch on the YAML being found, inverting the either/or.)
        if os.path.exists(yaml_file_cand) or os.path.exists(yml_file_cand):
            yaml_file_found = yaml_file_cand if os.path.exists(yaml_file_cand) else yml_file_cand
            with open(yaml_file_found, 'r') as cf:
                config_info = yaml.safe_load(cf)
                config_format = "yaml"
        elif os.path.exists(json_file_cand):
            with open(json_file_cand, 'r') as cf:
                config_info = json.load(cf)
                config_format = "json"

        return config_format, config_info
    
    @abstractmethod
    def _publish_configuration(self, venue: str, user: str, config_class: str, config_name: str, config_format: str, config_info: str, credentials: Dict[str, Tuple[str, str]]):
        """
            Publish a configuration to a remote store.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration.
            :param config_format: File format ``json`` or ``yaml``.
            :param config_info: Configuration data to persist.
            :param credentials: Mapping of host to ``(user, password)`` pairs.
        """
        return

    @abstractmethod
    def _retrieve_configuration(self, venue: str, user: str, config_class: str, config_name: str,  credentials: Dict[str, Tuple[str, str]]) -> Union[Tuple[str, dict], Tuple[None, None]]:
        """
            Retrieve a configuration from a remote store.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration to retrieve.
            :param credentials: Mapping of host to ``(user, password)`` pairs.

            :returns: Tuple of configuration format and data or ``(None, None)``.
        """
        return

    def _save_local_config(self, local_store: str, venue: str, user: str, config_class: str, config_name: str, config_format: str, config_info):
        """
            Saves a configuration file locally.

            :param local_store: Path to the local configuration root.
            :param venue: Venue identifier.
            :param user: User name for the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration.
            :param config_format: File format ``json`` or ``yaml``.
            :param config_info: Configuration data to persist.

            :raises: ValueError when the format or a path component is not valid; nothing is written then.
        """

        # Validate before anything is created, the format and name may come from a remote document.
        validate_config_file_parts(config_class, config_name, config_format)

        private = config_class in PRIVATE_CONFIG_CLASSES

        if not os.path.exists(local_store):
            os.makedirs(local_store)

        local_config_dir = os.path.join(local_store, config_class)
        ensure_config_directory(local_config_dir, private)

        local_config_file = os.path.join(local_config_dir, f"{config_name}.{config_format}")
        write_config_file(local_config_file, config_format, config_info, private)

        return