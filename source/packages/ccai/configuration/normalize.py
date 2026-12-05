"""
.. module:: normalize
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Helper functions used to normalize configuration input data.

.. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import List, Sequence, Union

import os
import re

SEPARATOR = ";"

# The separator ``ccai.thisapp`` uses when it exports a list valued setting to the environment of a
# child process (``ENVIRONMENT_LIST_SEP``).  The list settings accept it in addition to ``SEPARATOR``
# so a child process reads back the same items its parent resolved.
ENVIRONMENT_LIST_SEPARATOR = ","

SETTING_LIST_SEPARATORS = (SEPARATOR, ENVIRONMENT_LIST_SEPARATOR)

mime_source_prefixes = [
    "http://",
    "https://",
    "dir://",
    "mongodb://",
    "couchdb://"
]

def starts_with_mime_prefix(uri: str):
    swmp = False

    for prefix in mime_source_prefixes:
        if uri.startswith(prefix):
            swmp = True
            break

    return swmp

def normalize_source_path_list(paths: List[str]):
    norm_paths: List[str] = []

    for nxt_path in paths:
        # Strip first so a URI that follows a separator and a space keeps its scheme, and
        # skip empty items, which would otherwise expand to the current directory.
        nxt_path = nxt_path.strip()
        if len(nxt_path) == 0:
            continue

        if not starts_with_mime_prefix(nxt_path):
            nxt_full_path = os.path.abspath(os.path.expandvars(os.path.expanduser(nxt_path)))
            norm_paths.append(nxt_full_path)
        else:
            norm_paths.append(nxt_path)

    return norm_paths

def normalize_file_path_list(paths: List[str]):
    norm_paths: List[str] = []

    for nxt_path in paths:
        if nxt_path.startswith("file://"):
            nxt_path = nxt_path.replace("file://", "", 1)

        nxt_full_path = os.path.abspath(os.path.expandvars(os.path.expanduser(nxt_path.strip())))
        norm_paths.append(nxt_full_path)

    return norm_paths

def split_list_value(list_val: str, sep: Union[str, Sequence[str]]=SEPARATOR) -> List[str]:
    """
        Splits a list value on one or more separators, strips each item and drops empty items.

        :param list_val: The text value to split.
        :param sep: A separator or a sequence of separators.

        :returns: The list of stripped, non-empty items.
    """
    if isinstance(sep, str):
        cand_items = list_val.split(sep)
    else:
        sep_exp = "|".join(re.escape(nxt_sep) for nxt_sep in sep)
        cand_items = re.split(sep_exp, list_val)

    rtnval = [nxt_item.strip() for nxt_item in cand_items if len(nxt_item.strip()) > 0]

    return rtnval


def split_and_normalize_name_list(names_val: str, sep: Union[str, Sequence[str]]=SEPARATOR) -> List[str]:

    norm_names: List[str] = split_list_value(names_val, sep)

    return norm_names


def split_and_normalize_path_list(paths_val: str, sep: Union[str, Sequence[str]]=SEPARATOR):

    paths: List[str] = split_list_value(paths_val, sep)
    norm_paths = normalize_file_path_list(paths)

    return norm_paths

def split_and_normalize_source_list(sources_val: str, sep: Union[str, Sequence[str]]=SEPARATOR) -> List[str]:

    search_sources: List[str] = split_list_value(sources_val, sep)
    norm_sources = normalize_source_path_list(search_sources)

    return norm_sources


def convert_name_list_setting(names_val: str) -> List[str]:
    """
        Converter for the ``AM_CONFIG_*_NAMES`` settings.  Accepts ``;`` (the documented separator)
        and ``,`` (the separator ``ccai.thisapp`` uses when it exports a list to a child process).
    """
    rtnval = split_and_normalize_name_list(names_val, sep=SETTING_LIST_SEPARATORS)
    return rtnval


def convert_path_list_setting(paths_val: str) -> List[str]:
    """
        Converter for the ``AM_CONFIG_*_FILES`` settings.  Accepts ``;`` and ``,`` as separators.
    """
    rtnval = split_and_normalize_path_list(paths_val, sep=SETTING_LIST_SEPARATORS)
    return rtnval


def convert_source_list_setting(sources_val: str) -> List[str]:
    """
        Converter for the ``AM_CONFIG_*_SOURCES`` settings.  Accepts ``;`` and ``,`` as separators.
    """
    rtnval = split_and_normalize_source_list(sources_val, sep=SETTING_LIST_SEPARATORS)
    return rtnval
