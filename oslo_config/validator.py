#!/usr/bin/env python3
# Copyright 2018 Red Hat, Inc.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

"""Configuration Validator

Uses the sample config generator configuration file to retrieve a list of all
the available options in a project, then compares it to what is configured in
the provided file.  If there are any options set that are not defined in the
project then it returns those errors.
"""

import importlib.metadata
import logging
import re
import sys
from typing import Any, cast

import yaml

from oslo_config import cfg
from oslo_config import generator

VALIDATE_DEFAULTS_EXCLUSIONS = [
    '.*_ur(i|l)',
    '.*connection',
    'password',
    'username',
    'my_ip',
    'host(name)?',
    'glance_api_servers',
    'osapi_volume_listen',
    'osapi_compute_listen',
]

_validator_opts = [
    cfg.MultiStrOpt(
        'namespace',
        help='Option namespace under "oslo.config.opts" in which to query '
        'for options.',
    ),
    cfg.StrOpt('input-file', required=True, help='Config file to validate.'),
    cfg.StrOpt(
        'opt-data',
        help='Path to a YAML file containing definitions of options, as '
        'output by the config generator.',
    ),
    cfg.BoolOpt(
        'check-defaults',
        default=False,
        help='Report differences between the sample values and current '
        'values.',
    ),
    cfg.ListOpt(
        'exclude-options',
        default=VALIDATE_DEFAULTS_EXCLUSIONS,
        help='Exclude options matching these patterns when comparing '
        'the current and sample configurations.',
    ),
    cfg.BoolOpt(
        'fatal-warnings',
        default=False,
        help='Report failure if any warnings are found.',
    ),
    cfg.MultiStrOpt(
        'exclude-group',
        default=[],
        help='Groups that should not be validated if they are present in the '
        'specified input-file. This may be necessary for dynamically '
        'named groups which do not appear in the sample config data.',
    ),
    cfg.BoolOpt(
        'validate-type',
        default=False,
        help='Check data provided for each option by validating against '
        'the option\'s type.',
    ),
]


LOG = logging.getLogger(__name__)


KNOWN_BAD_GROUPS = ['keystone_authtoken']


def _register_cli_opts(conf: cfg.ConfigOpts) -> None:
    """Register the formatter's CLI options with a ConfigOpts instance.

    Note, this must be done before the ConfigOpts instance is called to parse
    the configuration.

    :param conf: a ConfigOpts instance
    :raises: DuplicateOptError, ArgsAlreadyParsedError
    """
    conf.register_cli_opts(_validator_opts)


def _validate_deprecated_opt(
    group: str, option: str, opt_data: dict[str, Any]
) -> bool:
    if group not in opt_data['deprecated_options']:
        return False
    name_data = [o['name'] for o in opt_data['deprecated_options'][group]]
    name_data += [o.get('dest') for o in opt_data['deprecated_options'][group]]
    return option in name_data


def _validate_defaults(
    sections: dict[str, dict[str, list[str]]],
    opt_data: dict[str, Any],
    conf: cfg.ConfigOpts,
) -> bool:
    """Compares the current and sample configuration and reports differences

    :param sections: a mapping of section names to dicts of config values
    :param opt_data: machine readable data from the generator instance
    :param conf: ConfigOpts instance
    :returns: boolean wether or not warnings were reported
    """
    warnings = False
    # Generating regex objects from ListOpt
    exclusion_regexes = []
    for pattern in conf.exclude_options:
        exclusion_regexes.append(re.compile(pattern))
    for group, opts in opt_data['options'].items():
        if group in conf.exclude_group:
            continue
        if group not in sections:
            LOG.warning(
                'Group %s from the sample config is not defined in input-file',
                group,
            )
            continue
        for opt in opts['opts']:
            # We need to convert the defaults into a list to find
            # intersections. defaults are only a list if they can
            # be defined multiple times, but configparser only
            # returns list
            if not isinstance(opt['default'], list):
                defaults = [str(opt['default'])]
            else:
                defaults = opt['default']

            # Apparently, there's multiple naming conventions for
            # options, 'name' is mostly with hyphens, and 'dest'
            # is represented with underscores.
            opt_names = {opt['name'], opt.get('dest')}
            if not opt_names.intersection(sections[group]):
                continue
            try:
                value = sections[group][opt['name']]
                keyname = opt['name']
            except KeyError:
                value = sections[group][opt.get('dest')]
                keyname = opt.get('dest')

            if any(rex.fullmatch(keyname) for rex in exclusion_regexes):
                LOG.info(
                    '%s/%s Ignoring option because it is part of the excluded '
                    'patterns. This can be changed with the --exclude-options '
                    'argument',
                    group,
                    keyname,
                )
                continue

            if len(value) > 1:
                LOG.info('%s/%s defined %s times', group, keyname, len(value))
            if not opt['default']:
                LOG.warning(
                    '%s/%s sample value is empty but input-file has %s',
                    group,
                    keyname,
                    ", ".join(value),
                )
                warnings = True
            elif not frozenset(defaults).intersection(value):
                LOG.warning(
                    '%s/%s sample value %s is not in %s',
                    group,
                    keyname,
                    defaults,
                    value,
                )
                warnings = True
    return warnings


def _validate_opt_presence(
    group: str, option: str, opt_data: dict[str, Any]
) -> bool:
    if group not in opt_data['options']:
        return False
    name_data = [o['name'] for o in opt_data['options'][group]['opts']]
    name_data += [o.get('dest') for o in opt_data['options'][group]['opts']]
    return option in name_data


def _validate_opt_type(
    conf: cfg.ConfigOpts,
    section: str,
    options: dict[str, list[Any]],
    option_name: str,
    organized_options: dict[str, dict[str, dict[str, cfg.Opt]]],
) -> bool:
    # Look for the option in organized_options, first one that matches
    # the section and option_name wins.
    option: cfg.Opt | None = None
    for namespace in conf.namespace:
        if namespace in organized_options:
            if section in organized_options[namespace]:
                if option_name in organized_options[namespace][section]:
                    option = organized_options[namespace][section][option_name]
                    break

    if option is None:
        LOG.warning(
            "Couldn't find option '%s' in organized_options", option_name
        )
        return False

    if option.type is None:
        LOG.warning("Couldn't get the type of '%s'.", option_name)
        return False

    try:
        # Validates the value(s) of the option by using the option's
        # own type.__call__ method.
        for value in options[option_name]:
            option.type(conf._substitute(value, section, None))
    except ValueError as e:
        LOG.warning(
            "A value of option '%s' failed type validation: %s",
            option_name,
            str(e),
        )
        return False

    LOG.info("%s.%s passed type validation", section, option_name)

    return True


def load_opt_data(conf: cfg.ConfigOpts) -> dict[str, Any]:
    with open(conf.opt_data) as f:
        return cast(dict[str, Any], yaml.safe_load(f))


def _organized_options(
    conf: cfg.ConfigOpts, groups: dict[str, generator._GroupInfo]
) -> dict[str, dict[str, dict[str, cfg.Opt]]]:
    organized_options: dict[str, dict[str, dict[str, cfg.Opt]]] = {}

    for group_name, group_info in groups.items():
        for item in groups[group_name]['namespaces']:
            if item[0] in conf.namespace:
                if item[0] not in organized_options:
                    organized_options[item[0]] = {}
                # Index by name
                organized_options[item[0]][group_name] = {
                    opt.name: opt for opt in item[1]
                }
                # Also index by dest
                organized_options[item[0]][group_name].update(
                    {opt.dest: opt for opt in item[1]}
                )

    return organized_options


def _validate(conf: cfg.ConfigOpts) -> int:
    conf.register_opts(_validator_opts)

    if conf.input_file is None:
        raise RuntimeError('--input-file must be specified')

    sections: dict[str, dict[str, list[str]]] = {}
    parser = cfg.ConfigParser(conf.input_file, sections)
    parser.parse()
    warnings = False
    errors = False

    if conf.opt_data is None and conf.namespace is None:
        raise RuntimeError(
            'Either --config-file or --namespace must be specified'
        )

    opt_data: dict[str, Any] | None = None
    if conf.opt_data:
        opt_data = load_opt_data(conf)

    namespaces = conf.namespace

    # Try to get the namespace from the loaded opt_data if it's not already
    # specified.
    if not namespaces and opt_data is not None:
        try:
            generator_options = opt_data.get('generator_options')
            if generator_options:
                namespaces = generator_options['namespace']
            LOG.info('namespaces loaded from opt_data')
        except Exception as e:
            LOG.warning('Could not find namespace information: %s', e)

    groups: dict[str, generator._GroupInfo] = {}
    organized_options: dict[str, dict[str, dict[str, cfg.Opt]]] = {}
    # Load additional information if namespaces are available.
    if namespaces:
        groups = generator._get_groups(generator._list_opts(namespaces))
        opt_data = generator._generate_machine_readable_data(groups, conf)
        organized_options = _organized_options(conf, groups)

    if opt_data is None:
        raise RuntimeError('Could not load opt-data.')

    if not organized_options and conf.validate_type:
        raise RuntimeError(
            'Could not determine namespace information which is necessary for '
            '--validate-type. Please specify --namespace'
        )

    if conf.check_defaults:
        warnings = _validate_defaults(sections, opt_data, conf)
    for section, options in sections.items():
        if section in conf.exclude_group:
            continue
        for option in options:
            if _validate_deprecated_opt(section, option, opt_data):
                LOG.warning('Deprecated opt %s/%s found', section, option)
                warnings = True
            else:
                opt_present = _validate_opt_presence(section, option, opt_data)
                if opt_present:
                    if conf.validate_type and organized_options:
                        type_validated = _validate_opt_type(
                            conf,
                            section,
                            options,
                            option,
                            organized_options,
                        )
                        if not type_validated:
                            LOG.error(
                                'Option "%s" from group "%s" '
                                'has a value which failed it\'s option type '
                                'validation.',
                                option,
                                section,
                            )
                            errors = True
                else:
                    if section in KNOWN_BAD_GROUPS:
                        LOG.info(
                            'Ignoring missing option "%s" from group '
                            '"%s" because the group is known to have '
                            'incomplete sample config data and thus '
                            'cannot be validated properly.',
                            option,
                            section,
                        )
                        continue
                    LOG.error(
                        '%s/%s is not part of the sample config',
                        section,
                        option,
                    )
                    errors = True
    if errors or (warnings and conf.fatal_warnings):
        return 1
    return 0


def main() -> int:
    """The main function of oslo-config-validator."""
    version = importlib.metadata.version('oslo.config')
    logging.basicConfig(level=logging.INFO)
    conf = cfg.ConfigOpts()
    _register_cli_opts(conf)
    try:
        conf(sys.argv[1:], version=version)
    except cfg.RequiredOptError:
        conf.print_help()
        if not sys.argv[1:]:
            raise SystemExit(1)
        raise
    return _validate(conf)


if __name__ == '__main__':
    sys.exit(main())
