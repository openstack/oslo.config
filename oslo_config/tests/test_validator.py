# Copyright 2019 Red Hat, Inc.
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

import copy
from typing import Any
from unittest import mock

import fixtures
from oslotest import base

from oslo_config import cfg
from oslo_config import fixture
from oslo_config import types
from oslo_config import validator


class CustomTestType(types.ConfigType[str]):
    def __init__(self, type_name: str = 'custom test type value') -> None:
        super().__init__(type_name=type_name)
        self.called = False

    def __call__(self, value: Any) -> Any:
        self.called = True
        if value is None or value == 'abracadabra':
            return value
        raise ValueError("You didn't say the magic word!")

    def _formatter(self, value: Any) -> Any:
        return value

    def reset(self):
        self.called = False


OPT_DATA = {
    "options": {
        "foo": {
            "opts": [
                {
                    "name": "opt",
                    "default": 1,
                    "type": "integer value",
                    "namespace": "test",
                }
            ]
        },
        "bar": {
            "opts": [
                {
                    "name": "opt",
                    "default": 2,
                    "type": "integer value",
                    "namespace": "test",
                },
                {
                    "name": "inter",
                    "default": 3,
                    "type": "integer value",
                    "namespace": "test",
                },
                {
                    "name": "foo-bar",
                    "dest": "foo_bar",
                    "default": 2,
                    "type": "integer value",
                    "namespace": "test",
                },
                {
                    "name": "bar-foo",
                    "dest": "bar_foo",
                    "default": 2,
                    "type": "integer value",
                    "namespace": "test",
                },
                {
                    "name": "custom",
                    "default": "abracadabra",
                    "type": "custom test type value",
                    "namespace": "test",
                },
                {
                    "name": "float",
                    "default": 1.0,
                    "type": "float type",
                    "namespace": "test",
                },
                {
                    "name": "port",
                    "default": 80,
                    "type": "port",
                    "namespace": "test",
                },
                {
                    "name": "int_list",
                    "default": [1, 2, 3],
                    "type": "list value",
                    "namespace": "test",
                },
            ]
        },
    },
    "deprecated_options": {"bar": [{"name": "opt", "default": 3}]},
    "generator_options": {
        "namespace": ["test"],
    },
}
# NOTE(clif): Should stay in-sync with OPT_DATA.
FOO_OPTS = [
    cfg.IntOpt('opt', default=1),
]
# NOTE(clif): Should stay in-sync with OPT_DATA.
CUSTOM_TEST_TYPE = CustomTestType()
OPT_CUSTOM_TEST_TYPE = cfg.Opt('custom', type=CUSTOM_TEST_TYPE)
BAR_OPTS = [
    cfg.IntOpt('opt', default=2),
    cfg.IntOpt('inter', dest='inter', default=3),
    cfg.IntOpt('foo-bar', dest='foo_bar', default=2),
    cfg.IntOpt('bar-foo', dest='bar_foo', default=2),
    cfg.FloatOpt('float', default=1.0, min=0.0, max=10.0),
    cfg.PortOpt('port', default=80),
    cfg.ListOpt('int_list', item_type=types.Integer(), default=[1, 2, 3]),
    OPT_CUSTOM_TEST_TYPE,
]
# NOTE(clif): Should stay in-sync with OPT_DATA.
ORGANIZED_OPTS: dict[str, dict[str, dict[str, cfg.Opt]]] = {
    'test': {
        'foo': {opt.name: opt for opt in FOO_OPTS},
        'bar': {opt.name: opt for opt in BAR_OPTS},
    }
}
ORGANIZED_OPTS['test']['foo'].update({opt.dest: opt for opt in FOO_OPTS})
ORGANIZED_OPTS['test']['bar'].update({opt.dest: opt for opt in BAR_OPTS})
VALID_CONF = """
[foo]
opt = 1
[bar]
opt = 3
foo-bar = 3
bar_foo = 3
"""
DEPRECATED_CONF = """
[bar]
opt = value
"""
INVALID_CONF = """
[foo]
opts = value
"""
MISSING_GROUP_CONF = """
[oo]
opt = value
"""
TYPE_VALIDATION_FAILURE_CONF = """
[bar]
foo-bar = notaninteger
float = notafloat
port = 1000000
int_list = [aa, bb, cc]
"""
TYPE_VALIDATION_AND_SUBSTITUTION_CONF = """
[bar]
inter = 5
foo-bar = $inter
custom = abracadabra
"""


class TestValidator(base.BaseTestCase):
    def setUp(self):
        super().setUp()
        self.conf = cfg.ConfigOpts()
        self.conf.register_opts(FOO_OPTS, 'foo')
        self.conf.register_opts(BAR_OPTS, 'bar')
        self.conf_fixture = self.useFixture(fixture.Config(self.conf))
        validator._register_cli_opts(self.conf)
        CUSTOM_TEST_TYPE.reset()

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_passing(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml', input_file='mocked.conf'
        )
        m = mock.mock_open(read_data=VALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_deprecated(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml', input_file='mocked.conf'
        )
        m = mock.mock_open(read_data=DEPRECATED_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_deprecated_fatal_warnings(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            fatal_warnings=True,
        )
        m = mock.mock_open(read_data=DEPRECATED_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(1, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_missing(self, mock_grmd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_grmd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml', input_file='mocked.conf'
        )
        m = mock.mock_open(read_data=INVALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(1, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_missing_group(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml', input_file='mocked.conf'
        )
        m = mock.mock_open(read_data=MISSING_GROUP_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(1, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_exclude_groups(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            exclude_group=['oo'],
        )
        m = mock.mock_open(read_data=MISSING_GROUP_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    def test_check_defaults(self, mock_gmrd, mock_lod):
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            check_defaults=True,
        )
        m = mock.mock_open(read_data=VALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

    def test_invalid_options(self):
        self.assertRaises(RuntimeError, validator._validate, self.conf)

    @mock.patch('oslo_config.validator.load_opt_data')
    def test__validate_raises_when_opt_data_is_not_loaded(self, mock_lod):
        mock_lod.return_value = None
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            check_defaults=True,
        )
        m = mock.mock_open(read_data=VALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertRaises(RuntimeError, validator._validate, self.conf)

    @mock.patch('oslo_config.validator.load_opt_data')
    def test__validate_raises_when_no_namespaces_available_and_validate_type(
        self, mock_lod
    ):
        modified_opt_data = copy.deepcopy(OPT_DATA)
        del modified_opt_data['generator_options']
        mock_lod.return_value = modified_opt_data
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            check_defaults=True,
            validate_type=True,
        )
        m = mock.mock_open(read_data=VALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertRaises(RuntimeError, validator._validate, self.conf)

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    @mock.patch('oslo_config.validator._organized_options')
    def test_validate_type(self, mock_org_opts, mock_gmrd, mock_lod):
        self.fake_logger = self.useFixture(fixtures.FakeLogger())
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        mock_org_opts.return_value = ORGANIZED_OPTS
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            validate_type=True,
            namespace=['test'],
        )
        m = mock.mock_open(read_data=VALID_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

        self.assertIn(
            "bar.foo-bar passed type validation",
            self.fake_logger.output,
        )

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    @mock.patch('oslo_config.validator._organized_options')
    def test_validate_type_with_substitution(
        self, mock_org_opts, mock_gmrd, mock_lod
    ):
        self.fake_logger = self.useFixture(fixtures.FakeLogger())
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        mock_org_opts.return_value = ORGANIZED_OPTS
        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            validate_type=True,
            namespace=['test'],
        )
        m = mock.mock_open(read_data=TYPE_VALIDATION_AND_SUBSTITUTION_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(0, validator._validate(self.conf))

        self.assertIn(
            "bar.foo-bar passed type validation",
            self.fake_logger.output,
        )
        # NOTE: Shows that the custom type validation method is called.
        self.assertTrue(CUSTOM_TEST_TYPE.called)

    @mock.patch('oslo_config.validator.load_opt_data')
    @mock.patch('oslo_config.generator._generate_machine_readable_data')
    @mock.patch('oslo_config.validator._organized_options')
    def test_validate_type_fails(self, mock_org_opts, mock_gmrd, mock_lod):
        self.fake_logger = self.useFixture(fixtures.FakeLogger())
        mock_lod.return_value = OPT_DATA
        mock_gmrd.return_value = OPT_DATA
        mock_org_opts.return_value = ORGANIZED_OPTS

        self.conf_fixture.config(
            opt_data='mocked.yaml',
            input_file='mocked.conf',
            validate_type=True,
            namespace=['test'],
        )
        m = mock.mock_open(read_data=TYPE_VALIDATION_FAILURE_CONF)
        with mock.patch('builtins.open', m):
            self.assertEqual(1, validator._validate(self.conf))

        # Make sure all the options we expect to fail, failed.
        for option_name in ('foo-bar', 'float', 'port', 'int_list'):
            self.assertIn(
                f'Option "{option_name}" from group "bar" has a value which '
                'failed it\'s option type validation.',
                self.fake_logger.output,
            )
