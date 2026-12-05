

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Dict, Tuple, Union

import re

from urllib.parse import quote

from ccai.errors.exceptions import ConfigurationError

from ccai.configuration.synchronization.configsynchronizerbase import ConfigSynchronizerBase


class CouchDbConfigSynchronizer(ConfigSynchronizerBase):
    """
        A couchdb configuration synchronizer.

        couchdb://https+somehost.eng.com:8888/somedb-prefix

        ..note: For couchdb, the configurations are stored in a database under a database which is a combination of the
                the 'database prefix' declared in the storage-uri combined with the venue.  For example, 'configdb-azure'.
                The name is lower cased and must be a legal CouchDB database name (start with a letter, then letters,
                digits and any of ``_$()+-/``).
                The configuration documents are stored with names based on the remaining grouping parameters.  The document
                name consists of the '<config-class>-<user>-<config-name>'.  For example 'landscapes-myron-apod-picluster'.
    """

    scheme = "couchdb"
    parse_exp = re.compile(r"couchdb://(?P<scheme>https|http)\+(?P<host>[a-zA-Z\.0-9\-]+)(?::(?P<port>[0-9]+))?/(?P<database_prefix>[a-zA-Z][a-zA-Z0-9_$()+\-]*)/?")

    # https://docs.couchdb.org/en/stable/api/database/common.html (PUT /{db})
    database_name_exp = re.compile(r"[a-z][a-z0-9_$()+/\-]*")

    def __init__(self, storage_uri: str, scheme: str, host: str, port: Union[int, None], database_prefix: str):
        """
            Initializes a CouchDB configuration synchronizer.

            :param storage_uri: Original storage URI.
            :param scheme: HTTP scheme for CouchDB.
            :param host: Host name of the CouchDB server.
            :param port: Optional port number.
            :param database_prefix: Prefix for database names.
        """
        super().__init__(storage_uri)

        self._storage_uri = storage_uri
        self._scheme = scheme
        self._host = host
        self._port = port
        self._database_prefix = database_prefix
        return

    @classmethod
    def parse(cls, uri: str) -> Union[None, "CouchDbConfigSynchronizer"]:
        """
            Parses a CouchDB configuration synchronizer URI.

            :param uri: URI to parse.

            :returns: A :class:`CouchDbConfigSynchronizer` instance or ``None``.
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

            scheme = matchinfo["scheme"]
            host = matchinfo["host"]

            port = None
            if matchinfo["port"] is not None:
                port = int(matchinfo["port"])
            
            database_prefix = matchinfo["database_prefix"]

            rtnobj = CouchDbConfigSynchronizer(uri, scheme, host, port, database_prefix)

        return rtnobj

    def _create_database_uri(self, venue: str) -> str:
        """
            Creates the URI of the database that holds the configurations of a venue, ``<prefix>-<venue>``.

            :param venue: Venue identifier for the configuration.

            :returns: The database URI.
            :raises: ConfigurationError when the database name is not a legal CouchDB database name.
        """

        database = f"{self._database_prefix}-{venue}".lower()
        if self.database_name_exp.fullmatch(database) is None:
            errmsg = (f"The CouchDB database name '{database}' built from the storage uri prefix and venue='{venue}' is not "
                      "a legal CouchDB database name (a letter, then letters, digits and _$()+-/).")
            raise ConfigurationError(errmsg)

        quoted_database = quote(database, safe="")

        if self._port is not None:
            dburi = f"{self._scheme}://{self._host}:{self._port}/{quoted_database}"
        else:
            dburi = f"{self._scheme}://{self._host}/{quoted_database}"

        return dburi

    def _publish_configuration(self, venue: str, user: str, config_class: str, config_name: str, config_format: str, config_info: str, credentials: Dict[str, Tuple[str, str]]):
        """
            Publish a configuration document to CouchDB.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.
            :param config_format: File format ``json`` or ``yaml``.
            :param config_info: Configuration data to persist.
            :param credentials: Mapping of host to ``(user, password)`` pairs.
        """

        dburi = self._create_database_uri(venue)

        document_name = f"{config_class}-{user}-{config_name}"

        import couchdb

        db = couchdb.Database(dburi)

        if credentials is not None and self._host in credentials:
            username, password = credentials[self._host]
            db.resource.credentials = (username, password)

        document_info = {
            "_id": document_name,
            "format": config_format,
            "config": config_info
        }

        # Updating an existing document requires its current revision, otherwise CouchDB answers with a conflict.
        existing_info = db.get(document_name)
        if existing_info is not None and "_rev" in existing_info:
            document_info["_rev"] = existing_info["_rev"]

        db.save(document_info)

        return

    def _retrieve_configuration(self, venue: str, user: str, config_class: str, config_name: str, credentials: Dict[str, Tuple[str, str]]) -> Union[Tuple[str, dict], Tuple[None, None]]:
        """
            Retrieve a configuration document from CouchDB.

            :param venue: Venue identifier for the configuration.
            :param user: User name used to namespace the configuration.
            :param config_class: Configuration class folder name.
            :param config_name: Name of the configuration document.
            :param credentials: Mapping of host to ``(user, password)`` pairs.

            :returns: Tuple of configuration format and data or ``(None, None)``.
        """

        config_format = None
        config_info = None

        dburi = self._create_database_uri(venue)

        document_name = f"{config_class}-{user}-{config_name}"

        import couchdb

        db = couchdb.Database(dburi)

        if credentials is not None and self._host in credentials:
            username, password = credentials[self._host]
            db.resource.credentials = (username, password)

        document_info = db.get(document_name)

        if document_info is not None:
            config_format = document_info["format"]
            config_info = document_info["config"]

        return config_format, config_info