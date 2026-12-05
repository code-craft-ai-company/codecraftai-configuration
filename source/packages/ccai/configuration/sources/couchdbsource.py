
__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, Optional, Tuple, Union

import logging
import re

from ccai.errors.exceptions import ConfigurationError

from ccai.configuration.configurationformat import ConfigurationFormat
from ccai.configuration.sources.configurationsourcebase import (
    ConfigurationSourceBase,
    ConfigurationSourceError
)

logger = logging.getLogger()

class CouchDBSource(ConfigurationSourceBase):

    scheme = "couchdb"
    parse_exp = re.compile(r"couchdb://(?P<scheme>https|http)\+(?P<host>[a-zA-Z\.0-9\-]+)(?::(?P<port>[0-9]+))?/(?P<database>[a-z][a-z0-9_$()+\-]*)/?")

    def __init__(self, uri: str, cscheme: str, host: str, database: str, port: Optional[int], verify_certificate: bool = True):
        """
            Creates a configuration source that loads documents from CouchDB.

            :param uri: Original URI string.
            :param cscheme: Connection scheme ``http`` or ``https``.
            :param host: Host name of the CouchDB server.
            :param database: Database name containing configurations.
            :param port: Optional port for the server.
            :param verify_certificate: ``True`` to verify HTTPS certificates.
        """
        super().__init__(uri)
        self._cscheme = cscheme
        self._host = host
        self._database = database
        self._port = port
        self._verify_certificate = verify_certificate
        return

    @property
    def database(self) -> str:
        """
            Database name containing configurations.
        """
        return self._database

    @property
    def host(self) -> str:
        """
            Host name of the CouchDB server.
        """
        return self._host

    @property
    def port(self) -> int:
        """
            Port number for the CouchDB server.
        """
        return self._port

    @classmethod
    def parse(cls, uri: str, verify_certificate: bool = True) -> Union[None, "CouchDBSource"]:
        """
            Parses a CouchDB source URI.

            :param uri: URI to parse.
            :param verify_certificate: ``True`` to verify HTTPS certificates.

            :returns: A :class:`CouchDBSource` instance or ``None``.
        """

        rtnobj = None

        mobj = cls.parse_exp.fullmatch(uri)
        if mobj is not None:
            try:
                import couchdb
            except ImportError:
                errmsg = "You must install the 'couchdb' module in order to use couchdb sources."
                raise ConfigurationError(errmsg)

            matchinfo = mobj.groupdict()

            cscheme = matchinfo["scheme"]
            host = matchinfo["host"]

            port = None
            if matchinfo["port"] is not None:
                port = int(matchinfo["port"])
            
            database = matchinfo["database"]

            rtnobj = CouchDBSource(uri, cscheme, host, database, port, verify_certificate=verify_certificate)

        return rtnobj
    
    def try_load_configuration(self, config_name: str, credentials: Dict[str, Tuple[str, str]]) -> Union[Tuple[ConfigurationFormat, dict], Tuple[None, None]]:
        """
            Attempts to load a configuration document from CouchDB.

            :param config_name: Name of the configuration document.
            :param credentials: Mapping of host names to ``(user, password)`` pairs.

            :returns: Tuple of configuration format and data or ``(None, None)`` when the document does not exist.
            :raises: ConfigurationSourceError when the server cannot be reached or answers with an error.
        """
        config_info = None
        config_format = None

        dburi = None
        
        if self._port is not None:
            dburi = f"{self._cscheme}://{self._host}:{self._port}/{self._database}"
        else:
            dburi = f"{self._cscheme}://{self._host}/{self._database}"

        import couchdb
        import couchdb.http

        db = couchdb.Database(dburi)

        if not self._verify_certificate:
            db.resource.session.disable_ssl_verification()

        if credentials is not None and self._host in credentials:
            username, password = credentials[self._host]
            db.resource.credentials = (username, password)

        try:
            # 'Database.get' returns None when the document (or the database) does not exist.
            config_info = db.get(config_name)
        except (couchdb.http.HTTPError, couchdb.http.RedirectLimit, OSError) as dberr:
            errmsg = f"CouchDB configuration source failed. uri={self._uri} error={type(dberr).__name__}: {dberr}"
            raise ConfigurationSourceError(errmsg) from dberr

        if config_info is not None:
            config_format = ConfigurationFormat.JSON

        return config_format, config_info
