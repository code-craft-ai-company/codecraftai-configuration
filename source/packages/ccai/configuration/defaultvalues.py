"""
.. module:: defaultvalues
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module defining sentinel values used throughout configuration APIs.

.. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

class DefaultValues:
    NotSet = "(not-set)"


# The default (connect, read) timeout, in seconds, for HTTP requests made to configuration sources and
# configuration stores.  Without a timeout a request to an unresponsive server never returns.
DEFAULT_REQUEST_TIMEOUT = (10, 60)
