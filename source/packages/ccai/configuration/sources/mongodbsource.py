
__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, Optional, Tuple, Union

import logging
import re

from urllib.parse import quote_plus

from ccai.errors.exceptions import ConfigurationError

from ccai.configuration.configurationformat import ConfigurationFormat
from ccai.configuration.sources.configurationsourcebase import (
    ConfigurationSourceBase,
    ConfigurationSourceError
)

logger = logging.getLogger()

class MongoDBSource(ConfigurationSourceBase):

    scheme = "mongodb"
    parse_exp = re.compile(r"mongodb://(?P<host>[a-zA-Z\.0-9\-]+)(?::(?P<port>[0-9]+))?/(?P<database>[a-zA-Z\.0-9_\-]+)/(?P<collection>[a-zA-Z\.0-9_\-]+)/?")

    def __init__(self, uri: str, host: str, database: str, collection: str, verify_certificate: bool = True,
                 port: Optional[int] = None):
        """
            Initializes a MongoDB configuration source.

            :param uri: Source URI string.
            :param host: MongoDB host name.
            :param database: Database containing configurations.
            :param collection: Collection where configurations are stored.
            :param verify_certificate: Controls TLS certificate verification.
            :param port: Optional port of the MongoDB server.  Without a port the host is resolved as a
                         ``mongodb+srv`` (DNS seed list) host.
        """
        super().__init__(uri)
        self._host = host
        self._port = port
        self._database = database
        self._collection = collection
        self._verify_certificate = verify_certificate
        return
    
    @property
    def collection(self) -> str:
        """
            Name of the MongoDB collection storing configurations.
        """
        return self._collection

    @property
    def database(self) -> str:
        """
            Name of the MongoDB database containing configurations.
        """
        return self._database

    @property
    def host(self) -> str:
        """
            Host name of the MongoDB server.
        """
        return self._host

    @property
    def port(self) -> Optional[int]:
        """
            Port of the MongoDB server or ``None`` for a ``mongodb+srv`` host.
        """
        return self._port

    @classmethod
    def parse(cls, uri: str, verify_certificate: bool = True) -> Union[None, "MongoDBSource"]:
        """
            Parses a MongoDB source URI.

            :param uri: URI to parse.
            :param verify_certificate: Controls TLS certificate verification.

            :returns: A :class:`MongoDBSource` instance or ``None``.
        """

        rtnobj = None

        mobj = cls.parse_exp.fullmatch(uri)
        if mobj is not None:
            try:
                import pymongo
            except ImportError:
                errmsg = "You must install the 'pymongo' module in order to use mongodb sources."
                raise ConfigurationError(errmsg)

            matchinfo = mobj.groupdict()
            host = matchinfo["host"]
            port = None
            if matchinfo["port"] is not None:
                port = int(matchinfo["port"])
            database = matchinfo["database"]
            collection = matchinfo["collection"]
            rtnobj = MongoDBSource(uri, host, database, collection, verify_certificate=verify_certificate, port=port)

        return rtnobj

    def try_load_configuration(self, config_name: str, credentials: Dict[str, Tuple[str, str]]) -> Union[Tuple[ConfigurationFormat, dict], Tuple[None, None]]:
        """
            Attempts to load a configuration document from MongoDB.

            :param config_name: Name of the configuration to load.
            :param credentials: Mapping of host names to ``(user, password)`` pairs.

            :returns: Tuple of configuration format and data or ``(None, None)`` when the document does not exist.
            :raises: ConfigurationError when no credential is available for the host.
            :raises: ConfigurationSourceError when the server cannot be reached or the query fails.
        """
        config_info = None
        config_format = None

        if credentials is None or self._host not in credentials:
            errmsg = f"No credential was provided for the MongoDB configuration source host '{self._host}'. uri={self._uri}"
            raise ConfigurationError(errmsg)

        username, password = credentials[self._host]
        if self._port is None:
            dburi = f"mongodb+srv://{quote_plus(username)}:{quote_plus(password)}@{self._host}/?retryWrites=true&w=majority"
        else:
            dburi = f"mongodb://{quote_plus(username)}:{quote_plus(password)}@{self._host}:{self._port}/?retryWrites=true&w=majority"

        import pymongo
        import pymongo.errors

        client = pymongo.MongoClient(dburi, connect=False, tlsAllowInvalidCertificates=not self._verify_certificate)

        try:
            db = client[self._database]

            collection = db[self._collection]

            config_info = collection.find_one({"_id": config_name})
            if config_info is not None:
                config_format = ConfigurationFormat.JSON

        except pymongo.errors.PyMongoError as dberr:
            errmsg = f"MongoDB configuration source failed. uri={self._uri} error={type(dberr).__name__}: {dberr}"
            raise ConfigurationSourceError(errmsg) from dberr

        finally:
            client.close()

        return config_format, config_info
