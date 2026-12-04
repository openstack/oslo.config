# Licensed under the Apache License, Version 2.0 (the "License"); you may
# not use this file except in compliance with the License. You may obtain
# a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
# WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
# License for the specific language governing permissions and limitations
# under the License.

from collections.abc import Generator, Iterable, Set
from typing import Any, cast

from docutils import nodes
from docutils.parsers import rst
from docutils.parsers.rst import directives
from docutils.statemachine import StringList
import oslo_i18n
from sphinx import addnodes
from sphinx.application import Sphinx
from sphinx.builders import Builder
from sphinx.directives import ObjectDescription
from sphinx.domains import Domain
from sphinx.domains import ObjType
from sphinx.environment import BuildEnvironment
from sphinx.roles import XRefRole
from sphinx.util import logging
from sphinx.util.nodes import make_refnode
from sphinx.util.nodes import nested_parse_with_titles

from oslo_config import cfg
from oslo_config import generator

LOG = logging.getLogger(__name__)


def _list_table(
    headers: list[str],
    data: Iterable[tuple[str, str]],
    title: str = '',
    columns: list[int] | None = None,
) -> Generator[str, None, None]:
    """Build a list-table directive.

    :param add: Function to add one row to output.
    :param headers: List of header values.
    :param data: Iterable of row data, yielding lists or tuples with rows.
    """
    yield f'.. list-table:: {title}'
    yield '   :header-rows: 1'
    if columns:
        yield '   :widths: {}'.format(','.join(str(c) for c in columns))
    yield ''
    yield f'   - * {headers[0]}'
    for h in headers[1:]:
        yield f'     * {h}'
    for row in data:
        yield f'   - * {row[0]}'
        for r in row[1:]:
            yield f'     * {r}'


def _indent(text: str, n: int = 2) -> str:
    padding = ' ' * n
    # we don't want to indent blank lines so just output them as-is
    return '\n'.join(padding + x if x else '' for x in text.splitlines())


def _make_anchor_target(group_name: str, option_name: str) -> str:
    # We need to ensure this is unique across entire documentation
    # http://www.sphinx-doc.org/en/stable/markup/inline.html#ref-role
    target = f'{cfg._normalize_group_name(group_name)}.{option_name.lower()}'
    return target


_TYPE_DESCRIPTIONS = {
    cfg.StrOpt: 'string',
    cfg.BoolOpt: 'boolean',
    cfg.IntOpt: 'integer',
    cfg.FloatOpt: 'floating point',
    cfg.ListOpt: 'list',
    cfg.DictOpt: 'dict',
    cfg.MultiStrOpt: 'multi-valued',
    cfg.IPOpt: 'ip address',
    cfg.PortOpt: 'port number',
    cfg.HostnameOpt: 'hostname',
    cfg.URIOpt: 'URI',
    cfg.HostAddressOpt: 'host address',
    cfg._ConfigFileOpt: 'list of filenames',
    cfg._ConfigDirOpt: 'list of directory names',
}


_UNKNOWN_TYPE = 'unknown type'


def _get_choice_text(choice: Any) -> str:
    if choice is None:
        return '<None>'
    elif choice == '':
        return "''"
    return str(choice)


def _format_opt(opt: cfg.Opt, group_name: str) -> Generator[str, None, None]:
    opt_type = _TYPE_DESCRIPTIONS.get(type(opt), _UNKNOWN_TYPE)

    # NOTE(clif): If we don't have a type description handy, fall back to
    # trying to retrieve the type from opt.type if available.
    if opt_type == _UNKNOWN_TYPE and hasattr(opt, 'type'):
        opt_type = getattr(opt.type, 'type_name', _UNKNOWN_TYPE)

    yield f'.. oslo.config:option:: {opt.dest}'
    yield ''
    yield _indent(f':Type: {opt_type}')
    for default in generator._format_defaults(opt):
        if default:
            yield _indent(f':Default: ``{default}``')
        else:
            yield _indent(f':Default: ``{default!r}``')
    if (min_val := getattr(opt.type, 'min', None)) is not None:
        yield _indent(f':Minimum Value: {min_val}')
    if (max_val := getattr(opt.type, 'max', None)) is not None:
        yield _indent(f':Maximum Value: {max_val}')
    if choices := getattr(opt.type, 'choices', None):
        choices_text = ', '.join(
            [_get_choice_text(choice) for choice in choices]
        )
        yield _indent(f':Valid Values: {choices_text}')
    try:
        if opt.mutable:
            yield _indent(
                ':Mutable: This option can be changed without restarting.'
            )
    except AttributeError as err:
        # NOTE(dhellmann): keystoneauth defines its own Opt class,
        # and neutron (at least) returns instances of those
        # classes instead of oslo_config Opt instances. The new
        # mutable attribute is the first property where the API
        # isn't supported in the external class, so we can use
        # this failure to emit a warning. See
        # https://bugs.launchpad.net/keystoneauth/+bug/1548433 for
        # more details.
        import warnings

        if not isinstance(opt, cfg.Opt):
            warnings.warn(
                f'Incompatible option class for {opt.dest} '
                f'({opt.__class__!r}): {err}',
            )
        else:
            warnings.warn(
                f'Failed to fully format sample for {opt.dest}: {err}'
            )
    if opt.advanced:
        yield _indent(
            ':Advanced Option: Intended for advanced users and not used'
        )
        yield _indent(
            'by the majority of users, and might have a significant', 6
        )
        yield _indent('effect on stability and/or performance.', 6)

    if opt.sample_default:
        yield _indent('')
        yield _indent('This option has a sample default set, which means that')
        yield _indent(
            'its actual default value may vary from the one documented'
        )
        yield _indent('above.')

    help_text = opt.help
    if help_text:
        try:
            help_text = help_text % {'default': 'the value above'}
        except (TypeError, KeyError, ValueError):
            # There is no mention of the default in the help string,
            # the string had some unknown key, or the string contained
            # invalid formatting characters
            pass
        yield ''
        for line in help_text.strip().splitlines():
            yield _indent(line.rstrip())

    # We don't bother outputting this if not using new-style choices with
    # inline descriptions
    if (choices := getattr(opt.type, 'choices', None)) and not all(
        x is None for x in choices.values()
    ):
        yield ''
        yield _indent('.. rubric:: Possible values')
        for choice in choices:
            yield ''
            yield _indent(_get_choice_text(choice))
            yield _indent(
                _indent(choices[choice] or '<No description provided>')
            )

    if opt.deprecated_opts:
        yield ''
        for line in _list_table(
            ['Group', 'Name'],
            (
                (d.group or group_name, d.name or opt.dest or 'UNSET')
                for d in opt.deprecated_opts
            ),
            title='Deprecated Variations',
        ):
            yield _indent(line)

    if opt.deprecated_for_removal:
        yield ''
        yield _indent('.. warning::')
        if opt.deprecated_since:
            yield _indent(
                '   This option is deprecated for removal '
                f'since {opt.deprecated_since}.'
            )
        else:
            yield _indent('   This option is deprecated for removal.')
        yield _indent('   Its value may be silently ignored ')
        yield _indent('   in the future.')
        if opt.deprecated_reason:
            reason = ' '.join(
                [x.strip() for x in opt.deprecated_reason.splitlines()]
            )
            yield ''
            yield _indent('   :Reason: ' + reason)

    yield ''


def _format_group(
    namespace: str | None,
    group_name: str,
    group_obj: cfg.OptGroup | None,
) -> Generator[str, None, None]:
    yield f'.. oslo.config:group:: {group_name}'
    if namespace:
        yield f'   :namespace: {namespace}'
    yield ''

    if group_obj and group_obj.help:
        for line in group_obj.help.strip().splitlines():
            yield _indent(line.rstrip())
        yield ''


def _format_group_opts(
    namespace: str | None,
    group_name: str | None,
    group_obj: cfg.OptGroup | None,
    opt_list: list[cfg.Opt],
) -> Generator[str, None, None]:
    group_name = group_name or 'DEFAULT'
    LOG.debug('%s %s', namespace, group_name)

    yield from _format_group(namespace, group_name, group_obj)

    for opt in opt_list:
        yield from _format_opt(opt, group_name)


def _format_option_help(
    namespaces: list[str],
    split_namespaces: bool,
) -> Generator[str, None, None]:
    """Generate a series of lines of restructuredtext.

    Format the option help as restructuredtext and return it as a list
    of lines.
    """
    # Plugin discovery order depends on how the packages were installed.
    # Use the order the namespaces were requested in for reproducible output.
    order = {namespace: i for i, namespace in enumerate(namespaces)}
    opts = sorted(
        generator._list_opts(namespaces),
        key=lambda item: order.get(item[0], len(order)),
    )

    if split_namespaces:
        for namespace, opt_list in opts:
            for group, group_opts in opt_list:
                group_obj: cfg.OptGroup | None = None
                if isinstance(group, cfg.OptGroup):
                    group_name = group.name
                    group_obj = group
                elif group is not None:
                    group_name = group
                else:
                    group_name = 'DEFAULT'
                lines = _format_group_opts(
                    namespace=namespace,
                    group_name=group_name,
                    group_obj=group_obj,
                    opt_list=group_opts,
                )
                yield from lines
    else:
        # Merge the options from different namespaces that belong to
        # the same group together and format them without the
        # namespace.
        by_section: dict[str, list[cfg.Opt]] = {}
        group_objs: dict[str, cfg.OptGroup | None] = {}
        for ignore, opt_list in opts:
            for group, group_opts in opt_list:
                group_obj = None
                if isinstance(group, cfg.OptGroup):
                    group_name = group.name
                    group_obj = group
                elif group is not None:
                    group_name = group
                else:
                    group_name = 'DEFAULT'
                group_objs.setdefault(group_name, group_obj)
                by_section.setdefault(group_name, []).extend(group_opts)
        for group_name, group_opts in sorted(by_section.items()):
            lines = _format_group_opts(
                namespace=None,
                group_name=group_name,
                group_obj=group_objs.get(group_name),
                opt_list=group_opts,
            )
            yield from lines


class ShowOptionsDirective(rst.Directive):
    option_spec = {
        'split-namespaces': directives.flag,
        'config-file': directives.unchanged,
    }

    has_content = True

    def run(self) -> list[nodes.Node]:
        split_namespaces = 'split-namespaces' in self.options

        config_file = self.options.get('config-file')
        if config_file:
            LOG.info('loading config file %s', config_file)
            conf = cfg.ConfigOpts()
            conf.register_opts(generator._generator_opts)
            conf(
                args=['--config-file', config_file],
                project='oslo.config.sphinxext',
            )
            namespaces = conf.namespace[:]
        else:
            namespaces = [c.strip() for c in self.content if c.strip()]

        result = StringList()
        source_name = self.state.document.current_source

        for count, line in enumerate(
            _format_option_help(namespaces, split_namespaces)
        ):
            result.append(line, source_name, count)
            LOG.debug('%5d%s%s', count, ' ' if line else '', line)

        node = nodes.section()
        node.document = self.state.document

        # With the resolution for bug #1755783, we now parse the 'Opt.help'
        # attribute as rST. Unfortunately, there are a lot of broken option
        # descriptions out there and we don't want to break peoples' builds
        # suddenly. As a result, we disable 'warning-is-error' temporarily.
        # Users will still see the warnings but the build will continue.
        with logging.skip_warningiserror():
            nested_parse_with_titles(self.state, result, node)

        return node.children


class ConfigGroupXRefRole(XRefRole):
    "Handles :oslo.config:group: roles pointing to configuration groups."

    def __init__(self) -> None:
        super().__init__(
            warn_dangling=True,
        )

    def process_link(
        self,
        env: BuildEnvironment,
        refnode: nodes.Element,
        has_explicit_title: bool,
        title: str,
        target: str,
    ) -> tuple[str, str]:
        # The anchor for the group link is the group name.
        return target, target


class ConfigOptXRefRole(XRefRole):
    "Handles :oslo.config:option: roles pointing to configuration options."

    def __init__(self) -> None:
        super().__init__(
            warn_dangling=True,
        )

    def process_link(
        self,
        env: BuildEnvironment,
        refnode: nodes.Element,
        has_explicit_title: bool,
        title: str,
        target: str,
    ) -> tuple[str, str]:
        if not has_explicit_title:
            title = target
        if '.' in target:
            group, opt_name = target.split('.')
        else:
            group = 'DEFAULT'
            opt_name = target
        anchor = _make_anchor_target(group, opt_name)
        return title, anchor


class ConfigGroup(rst.Directive):
    required_arguments = 1
    optional_arguments = 0
    has_content = True
    option_spec = {
        'namespace': directives.unchanged,
    }

    def run(self) -> list[nodes.Node]:
        env = self.state.document.settings.env

        group_name = self.arguments[0]
        namespace = self.options.get('namespace')

        cached_groups = env.domaindata['oslo.config']['groups']

        # Store the current group for use later in option directives
        env.temp_data['oslo.config:group'] = group_name
        LOG.debug('oslo.config group %s', group_name)

        # Store the location where this group is being defined
        # for use when resolving cross-references later.
        # FIXME: This should take the source namespace into account, too
        cached_groups[group_name] = env.docname

        result = StringList()
        source_name = '<' + __name__ + '>'

        def _add(text: str) -> None:
            "Append some text to the output result view to be parsed."
            result.append(text, source_name)

        if namespace:
            title = f'{namespace}: {group_name}'
        else:
            title = group_name

        _add(title)
        _add('-' * len(title))
        _add('')
        for line in self.content:
            _add(line)
        node = nodes.section()
        node.document = self.state.document
        nested_parse_with_titles(self.state, result, node)

        first_child = cast(nodes.Element, node.children[0])

        # Compute the normalized target and set the node to have that
        # as an id
        target_name = cfg._normalize_group_name(group_name)
        first_child['ids'].append(target_name)

        indexnode = addnodes.index(entries=[])
        return [indexnode, *node.children]


class ConfigOption(ObjectDescription[str]):
    "Description of a configuration option (.. option)."

    def handle_signature(
        self, sig: str, signode: addnodes.desc_signature
    ) -> str:
        """Transform an option description into RST nodes."""
        optname = sig
        LOG.debug('oslo.config option %s', optname)
        # Insert a node into the output showing the option name
        signode += addnodes.desc_name(optname, optname)
        signode['allnames'] = [optname]
        return optname

    def add_target_and_index(
        self,
        firstname: str,
        sig: str,
        signode: addnodes.desc_signature,
    ) -> None:
        cached_options = self.env.domaindata['oslo.config']['options']
        # Look up the current group name from the processing context
        currgroup = self.env.temp_data.get('oslo.config:group') or 'DEFAULT'
        # Compute the normalized target name for the option and give
        # that to the node as an id
        target_name = _make_anchor_target(currgroup, sig)
        signode['ids'].append(target_name)
        self.state.document.note_explicit_target(signode)
        # Store the location of the option definition for later use in
        # resolving cross-references
        # FIXME: This should take the source namespace into account, too
        cached_options[target_name] = self.env.docname


class ConfigDomain(Domain):
    """oslo.config domain."""

    name = 'oslo.config'
    label = 'oslo.config'
    object_types = {
        'configoption': ObjType('configuration option', 'option'),
    }
    directives = {
        'group': ConfigGroup,
        'option': ConfigOption,
    }
    roles = {
        'option': ConfigOptXRefRole(),
        'group': ConfigGroupXRefRole(),
    }
    initial_data = {
        'options': {},
        'groups': {},
    }

    def resolve_xref(
        self,
        env: BuildEnvironment,
        fromdocname: str,
        builder: Builder,
        typ: str,
        target: str,
        node: addnodes.pending_xref,
        contnode: nodes.Element,
    ) -> nodes.reference | None:
        """Resolve cross-references"""
        if typ == 'option':
            docname = env.domaindata['oslo.config']['options'].get(target)
            if docname is None:
                return None
            _group_name, option_name = target.split('.', 1)
            return make_refnode(
                builder,
                fromdocname,
                docname,
                target,
                contnode,
                option_name,
            )
        if typ == 'group':
            docname = env.domaindata['oslo.config']['groups'].get(target)
            if docname is None:
                return None
            return make_refnode(
                builder,
                fromdocname,
                docname,
                target,
                contnode,
                target,
            )
        return None

    def merge_domaindata(
        self, docnames: Set[str], otherdata: dict[str, Any]
    ) -> None:
        for target, docname in otherdata['options'].items():
            if docname in docnames:
                self.data['options'][target] = docname

        for target, docname in otherdata['groups'].items():
            if docname in docnames:
                self.data['groups'][target] = docname


def setup(app: Sphinx) -> dict[str, Any]:
    # NOTE(dhellmann): Try to turn off lazy translation from oslo_i18n
    # so any translated help text or deprecation messages associated
    # with configuration options are treated as regular strings
    # instead of Message objects. Unfortunately this is a bit
    # order-dependent, and so it's still possible that importing code
    # from another module such as through the autodoc features, or
    # even through the plugin scanner, will turn lazy evaluation back
    # on.
    oslo_i18n.enable_lazy(False)
    app.add_directive('show-options', ShowOptionsDirective)
    app.add_domain(ConfigDomain)
    return {
        'parallel_read_safe': True,
        'parallel_write_safe': True,
    }
