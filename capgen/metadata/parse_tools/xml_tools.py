#!/usr/bin/env python3

"""XML helpers: schema-version probing, schema validation, nested-suite
expansion, and pretty-printed XML writing.
"""

import logging
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
import xml.dom.minidom

from .parse_source import CCPPError
from .parse_log import init_log, set_log_to_null


def find_schema_version(root):
    """Return the schema version as ``[major, minor]`` from the *root*'s
    ``version`` attribute.

    >>> find_schema_version(ET.fromstring('<model name="CAM" version="1.0"></model>'))
    [1, 0]
    >>> find_schema_version(ET.fromstring('<entry_id version="2.0"></entry_id>'))
    [2, 0]
    >>> find_schema_version(ET.fromstring('<model name="CAM" version="1.a"></model>')) #doctest: +IGNORE_EXCEPTION_DETAIL
    Traceback (most recent call last):
    CCPPError: Illegal version string, '1.a'
    Format must be <integer>.<integer>
    >>> find_schema_version(ET.fromstring('<model name="CAM" version="0.0"></model>')) #doctest: +IGNORE_EXCEPTION_DETAIL
    Traceback (most recent call last):
    CCPPError: Illegal version string, '0.0'
    Major version must be at least 1
    """
    if 'version' not in root.attrib:
        raise CCPPError("Version attribute required")
    version = root.attrib['version']
    versplit = version.split('.')
    try:
        if len(versplit) != 2:
            raise CCPPError('Major and minor version required')
        try:
            verbits = [int(x) for x in versplit]
        except ValueError as verr:
            raise CCPPError(verr) from verr
        if verbits[0] < 1:
            raise CCPPError('Major version must be at least 1')
        if verbits[1] < 0:
            raise CCPPError('Minor version must be non-negative')
    except CCPPError as verr:
        errstr = """Illegal version string, '{}'
        Format must be <integer>.<integer>"""
        ve_str = str(verr)
        if ve_str:
            errstr = ve_str + '\n' + errstr
        raise CCPPError(errstr.format(version)) from verr
    return verbits


def find_schema_file(schema_root, version, schema_path=None):
    """Return ``<schema_root>_v<major>_<minor>.xsd`` under *schema_path*
    (or the current directory), or ``None`` if no such file exists."""
    verstring = '_'.join([str(x) for x in version])
    schema_filename = "{}_v{}.xsd".format(schema_root, verstring)
    if schema_path:
        schema_file = os.path.join(schema_path, schema_filename)
    else:
        schema_file = schema_filename
    if os.path.exists(schema_file):
        return schema_file
    return None


def validate_xml_file(filename, version, logger, schema_path=None):
    """Validate *filename* against the suite schema for *version* using xmllint.

    *logger* may be ``None``, in which case this module's logger is used.
    """
    if logger is None:
        logger = logging.getLogger(__name__)
    if not os.path.isfile(filename):
        raise CCPPError("validate_xml_file: Filename, '{}', does not exist".format(filename))
    if not os.access(filename, os.R_OK):
        raise CCPPError("validate_xml_file: Cannot open '{}'".format(filename))
    if not schema_path:
        thispath = os.path.abspath(__file__)
        pdir = os.path.dirname(os.path.dirname(os.path.dirname(thispath)))
        schema_path = os.path.join(pdir, 'schema')
    schema_file = find_schema_file('suite', version, schema_path)
    if not (schema_file and os.path.isfile(schema_file)):
        verstring = '.'.join([str(x) for x in version])
        raise CCPPError(
            f"validate_xml_file: Cannot find suite schema for version {verstring},\n"
            f"            {schema_file} does not exist"
        )
    if not os.access(schema_file, os.R_OK):
        raise CCPPError(
            "validate_xml_file: Cannot open schema, '{}'".format(schema_file))

    xmllint = shutil.which('xmllint')
    if not xmllint:
        raise CCPPError(
            "validate_xml_file: xmllint not found, could not validate file {}".format(filename))

    logger.debug("Checking file {} against schema {}".format(filename, schema_file))
    cmd = [xmllint, '--noout', '--schema', schema_file, filename]
    cproc = subprocess.run(cmd, check=False, capture_output=True)
    if cproc.returncode == 0:
        # Some xmllint builds return 0 even when validation fails; double
        # check by looking for the literal 'validates' marker in output.
        result = b'validates' in cproc.stdout or b'validates' in cproc.stderr
    else:
        result = False
    if result:
        logger.debug(cproc.stdout)
        logger.debug(cproc.stderr)
        return result
    cmd_str = ' '.join(cmd)
    outstr = f"Execution of '{cmd_str}' failed with code: {cproc.returncode}\n"
    if cproc.stdout:
        outstr += f"{cproc.stdout.decode('utf-8', errors='replace').strip()}\n"
    if cproc.stderr:
        outstr += f"{cproc.stderr.decode('utf-8', errors='replace').strip()}\n"
    raise CCPPError(outstr)


def read_xml_file(filename, logger=None):
    """Read *filename* and return ``(tree, root)``.

    Raises ``CCPPError`` if the file is missing or unreadable.
    """
    if os.path.isfile(filename) and os.access(filename, os.R_OK):
        with open(filename, 'r', encoding='utf-8') as fh:
            try:
                tree = ET.parse(fh)
                root = tree.getroot()
            except ET.ParseError as perr:
                raise CCPPError(
                    "read_xml_file: Cannot read {}, {}".format(filename, perr)
                ) from perr
    elif not os.access(filename, os.R_OK):
        raise CCPPError("read_xml_file: Cannot open '{}'".format(filename))
    else:
        raise CCPPError(
            "read_xml_file: Filename, '{}', does not exist".format(filename))
    if logger:
        logger.debug(f"Reading XML file {filename}")
    return tree, root


def load_suite_by_name(suite_name, group_name, file, logger=None):
    """Load and return a suite or group element from a SDF file.

    Parameters
    ----------
    suite_name : str
        Name of the suite element to find.
    group_name : str or None
        Name of the group within the suite to find; ``None`` returns the
        whole suite.
    file : str
        Path to the XML file.
    logger : logging.Logger, optional

    Returns
    -------
    xml.etree.ElementTree.Element
        The matching suite or group element.
    """
    _, root = read_xml_file(file, logger)
    try:
        schema_version = find_schema_version(root)
    except CCPPError as verr:
        raise CCPPError(
            f"{verr} in nested suite XML file '{file}'"
        ) from verr
    if not validate_xml_file(file, schema_version, logger):
        raise CCPPError(f"Invalid suite definition file, '{file}'")
    if root.attrib.get("name") == suite_name:
        if group_name:
            for group in root.findall("group"):
                if group.attrib.get("name") == group_name:
                    return group
        else:
            return root
    emsg = f"Nested suite {suite_name}" \
         + (f", group {group_name}," if group_name else "") \
         + " not found" + (f" in file {file}" if file else "")
    raise CCPPError(emsg)


def replace_nested_suite(element, nested_suite, logger):
    """Replace a ``<nested_suite>`` element with the suite/group it references.

    Parameters
    ----------
    element : Element
        Parent of *nested_suite*.
    nested_suite : Element
        The ``<nested_suite>`` element to replace.  Its ``file=`` attribute
        must already be an absolute path (see :func:`resolve_nested_sdf`).
    logger : logging.Logger or None

    Returns
    -------
    str
        Name of the suite that was substituted in.
    """
    suite_name = nested_suite.attrib.get("name")
    group_name = nested_suite.attrib.get("group")
    file = nested_suite.attrib.get("file")
    if not file or not os.path.isabs(file):
        raise CCPPError(
            f"replace_nested_suite: <nested_suite name='{suite_name}'> needs "
            f"an absolute 'file' path, got '{file}'")
    referenced_suite = load_suite_by_name(suite_name, group_name, file,
                                          logger=logger)
    imported_content = [ET.fromstring(ET.tostring(child))
                        for child in referenced_suite]
    # When importing a single group at the suite level, wrap *all* of the
    # group's children in one fresh <group> so the parent's level isn't
    # changed (wrapping each child separately would produce several
    # groups with the same name).
    if element.tag == 'suite' and group_name:
        wrapper = ET.Element("group", attrib={"name": group_name})
        wrapper.extend(imported_content)
        imported_content = [wrapper]
    for item in imported_content:
        element.insert(list(element).index(nested_suite), item)
    element.remove(nested_suite)
    if logger:
        msg = f"Expanded nested suite '{suite_name}'" \
            + (f", group '{group_name}'," if group_name else "") \
            + (f" in file '{file}'" if file else "")
        logger.debug(msg.rstrip(','))
    return suite_name


#: Maximum depth of ``<nested_suite>`` nesting (a top-level SDF that
#: references a nested SDF is depth 1).  Deeper chains are almost
#: certainly a mistake; raise the limit here if a real suite needs it.
MAX_NESTED_SUITE_DEPTH = 10


def _nested_suite_elements(suite):
    """Return ``(parent, nested_suite)`` pairs, in document order, for every
    ``<nested_suite>`` element in *suite*.

    The schema only allows ``<nested_suite>`` as a child of ``<suite>`` or
    of a ``<group>`` directly under ``<suite>``.

    >>> root = ET.fromstring('<suite><nested_suite name="a"/>'
    ...     '<group name="g"><scheme>s</scheme><nested_suite name="b"/></group>'
    ...     '</suite>')
    >>> [(p.tag, n.get('name')) for p, n in _nested_suite_elements(root)]
    [('suite', 'a'), ('group', 'b')]
    """
    pairs = []
    for child in suite:
        if child.tag == 'nested_suite':
            pairs.append((suite, child))
        elif child.tag == 'group':
            pairs.extend((child, gchild) for gchild in child
                         if gchild.tag == 'nested_suite')
    return pairs


def resolve_nested_sdf(file, containing_dir, top_dir=None, search_path=None,
                       logger=None):
    """Return the absolute path of the nested SDF named by a ``file=``
    attribute, or ``None`` if it cannot be found.

    An absolute *file* is used as is.  A relative *file* is looked for, in
    order, in:

    1. each directory of *search_path* (lets a host that calls
       :func:`expand_sdf` put override directories, such as user source
       modifications, first; capgen itself passes no search path);
    2. *containing_dir*, the directory of the SDF that contains the
       ``<nested_suite>`` element;
    3. *top_dir*, the directory of the top-level SDF.  This is where all
       relative paths were resolved before, so SDFs that relied on it keep
       working.

    If (2) finds a file and (3) holds a different file of the same name, a
    warning is logged, because older versions would have used (3).

    >>> import tempfile
    >>> tmp = tempfile.TemporaryDirectory()
    >>> sub = os.path.join(tmp.name, 'sub')
    >>> os.mkdir(sub)
    >>> for d in (tmp.name, sub):
    ...     _ = open(os.path.join(d, 'n.xml'), 'w').write('<suite/>')
    >>> resolve_nested_sdf('n.xml', sub, tmp.name) == os.path.join(sub, 'n.xml')
    True
    >>> resolve_nested_sdf('n.xml', sub, tmp.name, search_path=[tmp.name]) \\
    ...     == os.path.join(tmp.name, 'n.xml')
    True
    >>> resolve_nested_sdf('missing.xml', sub, tmp.name) is None
    True
    >>> tmp.cleanup()
    """
    if os.path.isabs(file):
        return file if os.path.isfile(file) else None
    search_dirs = []
    for sdir in list(search_path or []) + [containing_dir, top_dir]:
        if sdir and os.path.abspath(sdir) not in search_dirs:
            search_dirs.append(os.path.abspath(sdir))
    for sdir in search_dirs:
        candidate = os.path.join(sdir, file)
        if os.path.isfile(candidate):
            if (logger and top_dir and containing_dir and
                    sdir == os.path.abspath(containing_dir) and
                    sdir != os.path.abspath(top_dir)):
                legacy = os.path.join(os.path.abspath(top_dir), file)
                if os.path.isfile(legacy):
                    logger.warning(
                        "Nested SDF '%s' resolved to '%s' (next to the SDF "
                        "that references it); older versions used '%s'.",
                        file, candidate, legacy)
            return candidate
    return None


def _expand(suite, top_label, top_dir, search_path, logger, max_depth):
    """Expand every ``<nested_suite>`` in *suite* in place; return the
    absolute paths of the nested SDFs used, in the order first found.

    *top_label* names the top-level SDF in messages (a file path, or a
    directory for :func:`expand_nested_suites`); *top_dir* is its
    directory.
    """
    nested_files = []
    # For each pending <nested_suite> element: the chain of SDFs that led
    # to it, ending with the SDF that contains it.  Elements hash by
    # identity.
    chains = {elem: [top_label] for _, elem in _nested_suite_elements(suite)}
    while True:
        pairs = _nested_suite_elements(suite)
        if not pairs:
            return nested_files
        parent, nested = pairs[0]
        chain = chains.pop(nested)
        suite_name = nested.attrib.get("name")
        file = nested.attrib.get("file")
        if not file:
            raise CCPPError(
                f"<nested_suite name='{suite_name}'> in '{chain[-1]}' is "
                "missing the 'file' attribute")
        containing_dir = top_dir if len(chain) == 1 \
            else os.path.dirname(chain[-1])
        path = resolve_nested_sdf(file, containing_dir, top_dir=top_dir,
                                  search_path=search_path, logger=logger)
        if path is None:
            searched = list(search_path or []) + [containing_dir]
            if top_dir and top_dir not in searched:
                searched.append(top_dir)
            raise CCPPError(
                f"Cannot find nested SDF '{file}' (suite '{suite_name}') "
                f"referenced in '{chain[-1]}'; searched: "
                f"{', '.join(searched)}")
        if path in chain:
            raise CCPPError(
                "Circular nested suite reference: "
                + " -> ".join(chain + [path]))
        if len(chain) > max_depth:
            raise CCPPError(
                f"Nested suites are nested deeper than {max_depth} levels: "
                + " -> ".join(chain + [path]))
        if path not in nested_files:
            nested_files.append(path)
        nested.set("file", path)
        replace_nested_suite(parent, nested, logger)
        # Any new <nested_suite> elements came from *path*.
        for _, elem in _nested_suite_elements(suite):
            if elem not in chains:
                chains[elem] = chain + [path]


def expand_sdf(sdf_path, search_path=None, logger=None,
               max_depth=MAX_NESTED_SUITE_DEPTH):
    """Read the SDF *sdf_path* and expand its nested suites.

    This is the interface for hosts that need the expanded suite (or the
    list of nested SDF files) *before* running capgen, for example to find
    which schemes a suite calls or to decide whether capgen must re-run.
    It is also the only way to override nested SDFs: directories in
    *search_path* are searched first (see :func:`resolve_nested_sdf`).
    A host that uses it writes the result with :func:`write_xml_file` and
    passes that file to capgen, which then has nothing left to expand.
    Capgen itself calls this function, with no search path.

    The top-level SDF is not schema-validated here (capgen does that);
    each nested SDF is.  Schema v1 SDFs are returned unexpanded.

    Raises ``CCPPError`` if a nested SDF is missing, a reference is
    circular, or nesting is deeper than *max_depth*.

    Returns
    -------
    (xml.etree.ElementTree.Element, list of str)
        The expanded ``<suite>`` root and the absolute paths of all nested
        SDFs used, in the order first found.

    Examples
    --------
    >>> import tempfile
    >>> logger = init_log('xml_tools')
    >>> set_log_to_null(logger)
    >>> tmp = tempfile.TemporaryDirectory()
    >>> sub = os.path.join(tmp.name, 'sub')
    >>> os.mkdir(sub)
    >>> top = os.path.join(tmp.name, 'top.xml')
    >>> mid = os.path.join(sub, 'mid.xml')
    >>> leaf = os.path.join(sub, 'leaf.xml')
    >>> _ = open(top, 'w').write('<suite name="top" version="2.0">'
    ...     '<nested_suite name="mid" file="sub/mid.xml"/></suite>')
    >>> _ = open(mid, 'w').write('<suite name="mid" version="2.0">'
    ...     '<group name="g"><nested_suite name="leaf" group="g" '
    ...     'file="leaf.xml"/></group></suite>')
    >>> _ = open(leaf, 'w').write('<suite name="leaf" version="2.0">'
    ...     '<group name="g"><scheme>a</scheme><scheme>b</scheme></group>'
    ...     '</suite>')
    >>> root, nested = expand_sdf(top, logger=logger)
    >>> [s.text for s in root.iter('scheme')]
    ['a', 'b']
    >>> nested == [mid, leaf]
    True
    >>> tmp.cleanup()
    """
    _, root = read_xml_file(sdf_path, logger)
    try:
        version = find_schema_version(root)
    except CCPPError as verr:
        raise CCPPError(f"{verr} in suite XML file '{sdf_path}'") from verr
    if version[0] < 2:
        return root, []
    top_sdf = os.path.abspath(sdf_path)
    nested_files = _expand(root, top_sdf, os.path.dirname(top_sdf),
                           search_path, logger, max_depth)
    return root, nested_files


def expand_nested_suites(suite, default_path, logger=None):
    """Recursively expand every ``<nested_suite>`` element inside *suite*.

    Kept for existing callers; new code should use :func:`expand_sdf`,
    which also returns the nested SDF files and accepts a search path.  Relative ``file=`` attributes are resolved next
    to the SDF that contains them, then in *default_path*.

    Examples
    --------
    Expand a single group-less ``<nested_suite>`` reference in place (error
    paths — missing suites/groups, cycle detection — are covered by
    ``test_suite_xml.py``):

    >>> import tempfile
    >>> import xml.etree.ElementTree as ET
    >>> logger = init_log('xml_tools')
    >>> set_log_to_null(logger)
    >>> tmpdir = tempfile.TemporaryDirectory()
    >>> ref = os.path.join(tmpdir.name, "pbl.xml")
    >>> with open(ref, "w") as f:
    ...     _ = f.write('<suite name="pbl_suite" version="2.0">'
    ...                 '<group name="pbl"><scheme>pbl_scheme</scheme></group></suite>')
    >>> suite = ET.fromstring(
    ...     f'<suite name="top" version="2.0">'
    ...     f'<nested_suite name="pbl_suite" file="{ref}"/></suite>')
    >>> expand_nested_suites(suite, tmpdir.name, logger)
    >>> [g.attrib["name"] for g in suite.findall("group")]
    ['pbl']
    >>> tmpdir.cleanup()
    """
    _expand(suite, default_path, default_path, None, logger,
            MAX_NESTED_SUITE_DEPTH)


def write_xml_file(root, file_path, logger=None):
    """Pretty-print *root* to *file_path*, routed through write_if_changed.

    Unchanged regenerations preserve the on-disk mtime so downstream
    build tools don't rebuild.
    """

    def remove_whitespace_nodes(node):
        for child in list(node.childNodes):
            if child.nodeType == child.TEXT_NODE and not child.data.strip():
                node.removeChild(child)
            elif child.hasChildNodes():
                remove_whitespace_nodes(child)

    byte_string = ET.tostring(root, 'us-ascii')
    reparsed = xml.dom.minidom.parseString(byte_string)
    remove_whitespace_nodes(reparsed)
    pretty_xml = reparsed.toprettyxml(indent="  ")

    from .io_helpers import write_if_changed
    write_if_changed(file_path, pretty_xml, logger=logger)
