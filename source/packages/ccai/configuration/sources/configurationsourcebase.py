

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Tuple, Union

from abc import abstractmethod, ABC

from ccai.configuration.configurationformat import ConfigurationFormat


class ConfigurationSourceError(Exception):
    """
        Raised by a configuration source when the source could not answer, for example because the server
        returned an error status or could not be reached.  It is different from a configuration that was
        not found, which a source reports by returning ``(None, None)``.  :class:`ConfigurationLoader` turns
        it into a :class:`ConfigurationError` unless the caller passed ``allow_fallback=True``.
    """


class ConfigurationSourceBase(ABC):

    scheme: str = "not-set"

    def __init__(self, uri: str):
        """
            Initializes the configuration source base with its source URI.

            :param uri: The URI identifying the configuration source.
        """
        self._uri = uri
        return

    @property
    def uri(self):
        """
            The URI identifying the configuration source.
        """
        return self._uri

    @abstractmethod
    def parse(self, uri: str) -> Union[None, "ConfigurationSourceBase"]:
        """
            Parses a URI and returns a configuration source instance if
            the URI is valid for the implementing source type.

            :param uri: Source URI to parse.

            :returns: A configuration source instance or ``None``.
        """
        return

    @abstractmethod
    def try_load_configuration(self, config_name: str) -> Union[Tuple[ConfigurationFormat, dict], Tuple[None, None]]:
        """
            Attempts to load a configuration by name.

            :param config_name: Name of the configuration to load.

            :returns: Tuple of configuration format and configuration data or
                      ``(None, None)`` if not found.
        """
        return
