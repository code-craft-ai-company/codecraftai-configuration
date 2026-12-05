

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, Tuple, Union

import re

from urllib.parse import quote_plus

from ccai.errors.exceptions import ConfigurationError

from ccai.configuration.synchronization.configsynchronizerbase import ConfigSynchronizerBase

class MongoDbConfigSynchronizer(ConfigSynchronizerBase):
    """
        A directory configuration synchronizer.
    """

    scheme = "mongodb"
    parse_exp = re.compile(r"mongodb://(?P<host>[a-zA-Z\.0-9\-]+)(?::(?P<port>[0-9]+))?/(?P<database>[a-zA-Z\.0-9_\-]+)/?")

    def __init__(self, storage_uri: str, scheme: str, host: str, port: Union[int, None], database: str, verify_certificate: bool = True):
        """
            Initializes a MongoDB configuration synchronizer.

            :param storage_uri: Original storage URI.
            :param scheme: Connection scheme for MongoDB.
            :param host: Host name of the server.
            :param port: Optional port value.
            :param database: Name of the database.
            :param verify_certificate: Controls TLS certificate verification.
        """
        super().__init__(storage_uri)

        self._scheme = scheme
        self._host = host
        self._port = port
        self._database = database
        self._verify_certificate = verify_certificate
        return

    @classmethod
    def parse(cls, uri: str, verify_certificate: bool = True) -> Union[None, "MongoDbConfigSynchronizer"]:
        """
            Parses a MongoDB synchronizer URI.

            :param uri: URI to parse.
            :param verify_certificate: Controls TLS certificate verification.

            :returns: A :class:`MongoDbConfigSynchronizer` instance or ``None``.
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

            # The class 'scheme' attribute is the source of truth -- the parse_exp
            # has no 'scheme' capture group, so reading matchinfo["scheme"] raised
            # KeyError for every matching mongodb:// URI.
            scheme = cls.scheme
            host = matchinfo["host"]

            port = None
            if matchinfo["port"] is not None:
                port = int(matchinfo["port"])
            
            database = matchinfo["database"]

            rtnobj = MongoDbConfigSynchronizer(uri, scheme, host, port, database, verify_certificate=verify_certificate)

        return rtnobj

    def _create_connection_uri(self, credentials: Dict[str, Tuple[str, str]]) -> str:
        """
            Creates the MongoDB connection URI for the host.  Without a port the host is a ``mongodb+srv`` (DNS seed
            list) host, which does not allow a port; with a port a plain ``mongodb`` URI is used.

            :param credentials: Mapping of host to ``(user, password)`` pairs.

            :returns: The connection URI.
            :raises: ConfigurationError when no credential is available for the host.
        """

        if credentials is None or self._host not in credentials:
            errmsg = f"No credential was provided for the MongoDB configuration store host '{self._host}'. uri={self._storage_uri}"
            raise ConfigurationError(errmsg)

        username, password = credentials[self._host]

        if self._port is None:
            dburi = f"mongodb+srv://{quote_plus(username)}:{quote_plus(password)}@{self._host}/?retryWrites=true&w=majority"
        else:
            dburi = f"mongodb://{quote_plus(username)}:{quote_plus(password)}@{self._host}:{self._port}/?retryWrites=true&w=majority"

        return dburi

    def _publish_configuration(self, venue: str, user: str, config_class: str, config_name: str, config_format: str, config_info: str, credentials: Dict[str, Tuple[str, str]]):
        """
            Publish a configuration document to MongoDB.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.
            :param config_format: File format ``json`` or ``yaml``.
            :param config_info: Configuration data to persist.
            :param credentials: Mapping of host to ``(user, password)`` pairs.
        """
        
        dburi = self._create_connection_uri(credentials)

        document_name = f"{config_class}-{user}-{config_name}"

        document_info = {
            "_id": document_name,
            "format": config_format,
            "config": config_info
        }

        import pymongo

        client = pymongo.MongoClient(dburi, tlsAllowInvalidCertificates=not self._verify_certificate)

        try:
            db = client[self._database]

            collection = db[venue]

            # Replace the document when it was published before, insert it otherwise.
            collection.replace_one({"_id": document_name}, document_info, upsert=True)
        finally:
            client.close()

        return
    
    def _retrieve_configuration(self, venue: str, user: str, config_class: str, config_name: str, credentials: Dict[str, Tuple[str, str]]) -> Union[Tuple[str, dict], Tuple[None, None]]:
        """
            Retrieve a configuration document from MongoDB.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.
            :param credentials: Mapping of host to ``(user, password)`` pairs.

            :returns: Tuple of configuration format and data or ``(None, None)``.
        """
        
        config_format = None
        config_info = None

        dburi = self._create_connection_uri(credentials)

        document_name = f"{config_class}-{user}-{config_name}"

        import pymongo

        # tlsAllowInvalidCertificates is the inverse of "verify the certificate" --
        # when verify_certificate is True we must NOT allow invalid certificates.
        client = pymongo.MongoClient(dburi, tlsAllowInvalidCertificates=not self._verify_certificate)

        try:
            db = client[self._database]

            collection = db[venue]

            # Query by the same composite key used at publish time
            # (document_name), not config_name -- otherwise no document is found.
            document_info = collection.find_one({"_id": document_name})

            if document_info is not None:
                config_format = document_info["format"]
                config_info = document_info["config"]
        finally:
            client.close()

        return config_format, config_info