
__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, Optional, Tuple, Union

import http
import re
import json
import yaml

import requests

from ccai.configuration.configurationformat import ConfigurationFormat
from ccai.configuration.defaultvalues import DEFAULT_REQUEST_TIMEOUT
from ccai.configuration.sources.configurationsourcebase import (
    ConfigurationSourceBase,
    ConfigurationSourceError
)

EXTENSION_TO_CONFIG_FORMAT = {
    "yml": ConfigurationFormat.YAML,
    "yaml": ConfigurationFormat.YAML,
    "json": ConfigurationFormat.JSON
}


class HttpSource(ConfigurationSourceBase):

    scheme = "http"
    secure_scheme = "https"

    parse_http_exp = re.compile(r"http://(?P<baseurl>[\S]+)")
    parse_https_exp = re.compile(r"https://(?P<baseurl>[\S]+)")

    def __init__(self, uri: str, verify_certificate: bool = True,
                 timeout: Union[float, Tuple[float, float]] = DEFAULT_REQUEST_TIMEOUT):
        """
            Initializes an HTTP configuration source.

            :param uri: HTTP or HTTPS URI of the configuration location.
            :param verify_certificate: ``True`` to verify HTTPS certificates.
            :param timeout: The ``(connect, read)`` timeout in seconds for each request.
        """
        super().__init__(uri)
        self._verify_certificate = verify_certificate
        self._timeout = timeout
        return

    @classmethod
    def parse(cls, uri: str, verify_certificate: bool = True,
              timeout: Union[float, Tuple[float, float]] = DEFAULT_REQUEST_TIMEOUT) -> Union[None, "HttpSource"]:
        """
            Parses an HTTP(S) source URI.

            :param uri: URI to parse.
            :param verify_certificate: ``True`` to verify HTTPS certificates.
            :param timeout: The ``(connect, read)`` timeout in seconds for each request.

            :returns: A :class:`HttpSource` instance or ``None``.
        """

        rtnobj = None

        mobj = cls.parse_http_exp.match(uri)
        if mobj is not None:
            rtnobj = HttpSource(uri, verify_certificate=verify_certificate, timeout=timeout)
        
        mobj = cls.parse_https_exp.match(uri)
        if mobj is not None:
            rtnobj = HttpSource(uri, verify_certificate=verify_certificate, timeout=timeout)

        return rtnobj
    
    def try_load_configuration(self, config_name: str, credentials: Optional[Dict[str, Tuple[str, str]]] = None) -> Union[Tuple[ConfigurationFormat, dict], Tuple[None, None]]:
        """
            Attempts to load a configuration from an HTTP(S) endpoint.

            :param config_name: Name of the configuration to load.
            :param credentials: Optional mapping of credentials; ignored here.

            :returns: Tuple of configuration format and data or ``(None, None)`` when no file was found
                      (HTTP 404 for every extension).
            :raises: ConfigurationSourceError when the server cannot be reached or answers with a status
                     other than 200 or 404.
        """
        config_info = None
        config_format = None

        baseurl = self._uri.rstrip("/")

        for ext in ["yaml", "yml", "json"]:
            checkurl = f"{baseurl}/{config_name}.{ext}"

            try:
                resp = requests.get(checkurl, verify=self._verify_certificate, timeout=self._timeout)
            except requests.RequestException as rqerr:
                errmsg = f"Request to configuration source failed. url={checkurl} error={type(rqerr).__name__}: {rqerr}"
                raise ConfigurationSourceError(errmsg) from rqerr

            if resp.status_code == http.HTTPStatus.OK:
                config_format = EXTENSION_TO_CONFIG_FORMAT[ext]
                config_content = resp.content
                if config_format == ConfigurationFormat.YAML:
                    config_info = yaml.safe_load(config_content)
                    if config_info is None: # An empty (or comment only) file is an empty configuration
                        config_info = {}
                elif config_format == ConfigurationFormat.JSON:
                    config_info = json.loads(config_content)
                break

            elif resp.status_code != http.HTTPStatus.NOT_FOUND:
                errmsg = f"Configuration source answered with an unexpected status. url={checkurl} status={resp.status_code}"
                raise ConfigurationSourceError(errmsg)

        return config_format, config_info
