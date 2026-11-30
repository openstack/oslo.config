# Copyright 2013 Mirantis, Inc.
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

"""Type conversion and validation classes for configuration options.

Use these classes as values for the `type` argument to
:class:`oslo_config.cfg.Opt` and its subclasses.

.. versionadded:: 1.3
"""

import collections
from collections.abc import Callable, Iterable, KeysView
import operator
import re
import sys
import warnings
from typing import Any, Generic, cast

if sys.version_info >= (3, 13):
    from typing import TypeVar
else:
    from typing_extensions import TypeVar

import abc
import netaddr
import rfc3986

T = TypeVar('T')


class ConfigType(Generic[T], metaclass=abc.ABCMeta):
    NONE_DEFAULT: str = '<None>'

    def __init__(self, type_name: str = 'unknown type') -> None:
        self.type_name = type_name

    def format_defaults(
        self, default: Any, sample_default: Any = None
    ) -> list[str]:
        """Return a list of formatted default values."""
        if sample_default is not None:
            if isinstance(sample_default, str):
                default_str = sample_default
            else:
                default_str = self._formatter(sample_default)
        elif default is None:
            default_str = self.NONE_DEFAULT
        else:
            default_str = self._formatter(default)
        return [default_str]

    def quote_trailing_and_leading_space(self, str_val: Any) -> str:
        if not isinstance(str_val, str):
            warnings.warn(f'converting \'{str_val}\' to a string')
            str_val = str(str_val)
        if str_val.strip() != str_val:
            return f'"{str_val}"'
        return cast(str, str_val)

    def __call__(self, value: Any) -> T:
        raise NotImplementedError

    @abc.abstractmethod
    def _formatter(self, value: Any) -> str: ...


class String(ConfigType[str]):
    """String type.

    String values do not get transformed and are returned as str objects.

    :param choices: Optional sequence of either valid values or tuples of valid
        values with descriptions. Mutually exclusive with 'regex'.
    :param quotes: If True and string is enclosed with single or double quotes,
        will strip those quotes. Will signal error if string have quote at the
        beginning and no quote at the end. Turned off by default. Useful if
        used with container types like List.
    :param regex: Optional regular expression (string or compiled regex) that
        the value must match on an unanchored search. Mutually exclusive with
        'choices'.
    :param ignore_case: If True case differences (uppercase vs. lowercase)
        between 'choices' or 'regex' will be ignored; defaults to False.
    :param max_length: Optional integer. If a positive value is specified, a
        maximum length of an option value must be less than or equal to this
        parameter. Otherwise no length check will be done.
    :param type_name: Type name to be used in the sample config file.

    .. versionchanged:: 2.1
       Added *regex* parameter.

    .. versionchanged:: 2.5
       Added *ignore_case* parameter.

    .. versionchanged:: 2.7
       Added *max_length* parameter.
       Added *type_name* parameter.

    .. versionchanged:: 5.2
       The *choices* parameter will now accept a sequence of tuples, where each
       tuple is of form (*choice*, *description*)
    """

    choices: collections.OrderedDict[str, str | None] | None
    regex: re.Pattern[str] | None

    def __init__(
        self,
        choices: Any = None,
        quotes: bool = False,
        regex: str | re.Pattern[str] | None = None,
        ignore_case: bool = False,
        max_length: int | None = None,
        type_name: str = 'string value',
    ) -> None:
        super().__init__(type_name=type_name)
        if choices and regex:
            raise ValueError("'choices' and 'regex' cannot both be specified")

        self.ignore_case = ignore_case
        self.quotes = quotes
        self.max_length = max_length or 0

        if choices is not None:
            if not all(isinstance(choice, tuple) for choice in choices):
                choices = [(choice, None) for choice in choices]

            self.choices = collections.OrderedDict(choices)
        else:
            self.choices = None

        self.lower_case_choices: list[str] | None = None
        if self.choices is not None and self.ignore_case:
            self.lower_case_choices = [c.lower() for c in self.choices]

        if regex is not None:
            re_flags = re.IGNORECASE if self.ignore_case else 0

            # Check if regex is a string or an already compiled regex
            if isinstance(regex, str):
                self.regex = re.compile(regex, re_flags)
            else:
                self.regex = re.compile(regex.pattern, re_flags | regex.flags)
        else:
            self.regex = None

    def __call__(self, value: Any) -> str:
        str_value: str = str(value)
        if self.quotes and str_value:
            if str_value[0] in "\"'":
                if len(str_value) == 1 or str_value[-1] != str_value[0]:
                    raise ValueError(f'Non-closed quote: {str_value}')
                str_value = str_value[1:-1]

        if self.max_length > 0 and len(str_value) > self.max_length:
            raise ValueError(
                f"Value {str_value!r} exceeds maximum length {self.max_length}"
            )

        if self.regex and not self.regex.search(str_value):
            raise ValueError(
                f"Value {str_value!r} doesn't match regex "
                f"{self.regex.pattern!r}"
            )

        if self.choices is None:
            return str_value

        # Check for case insensitive
        choices: KeysView[str] | list[str]
        if self.ignore_case:
            assert self.lower_case_choices is not None
            processed_value = str_value.lower()
            choices = self.lower_case_choices
        else:
            processed_value = str_value
            choices = self.choices.keys()
        if processed_value in choices:
            return str_value

        raise ValueError(
            'Valid values are [{}], but found {}'.format(
                ', '.join([str(v) for v in self.choices]), repr(str_value)
            )
        )

    def __repr__(self) -> str:
        details = []
        if self.choices is not None:
            details.append(f"choices={list(self.choices.keys())!r}")
        if self.regex:
            details.append(f"regex={self.regex.pattern!r}")
        if details:
            return "String({})".format(",".join(details))
        return 'String'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, String):
            return False
        return (
            (self.__class__ == other.__class__)
            and (self.quotes == other.quotes)
            and (self.regex == other.regex)
            and (
                {x for x in self.choices or []}
                == {x for x in other.choices or []}
                if self.choices and other.choices
                else self.choices == other.choices
            )
        )

    def _formatter(self, value: Any) -> str:
        return self.quote_trailing_and_leading_space(value)


class MultiString(String):
    """Multi-valued string."""

    def __init__(self, type_name: str = 'multi valued') -> None:
        super().__init__(type_name=type_name)

    NONE_DEFAULT = ['']  # type: ignore[assignment]

    def format_defaults(
        self, default: Any, sample_default: Any = None
    ) -> list[str]:
        """Return a list of formatted default values."""
        if sample_default is not None:
            default_list = self._formatter(sample_default)
        elif not default:
            default_list = self.NONE_DEFAULT
        else:
            default_list = self._formatter(default)
        return default_list

    def _formatter(self, value: Any) -> list[str]:  # type: ignore[override]
        return [self.quote_trailing_and_leading_space(v) for v in value]


class Boolean(ConfigType[bool]):
    """Boolean type.

    Values are case insensitive and can be set using
    1/0, yes/no, true/false or on/off.

    :param type_name: Type name to be used in the sample config file.

    .. versionchanged:: 2.7

       Added *type_name* parameter.
    """

    TRUE_VALUES: list[str] = ['true', '1', 'on', 'yes']
    FALSE_VALUES: list[str] = ['false', '0', 'off', 'no']

    def __init__(self, type_name: str = 'boolean value') -> None:
        super().__init__(type_name=type_name)

    def __call__(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value

        s = value.lower()
        if s in self.TRUE_VALUES:
            return True
        elif s in self.FALSE_VALUES:
            return False
        else:
            raise ValueError(f'Unexpected boolean value {value!r}')

    def __repr__(self) -> str:
        return 'Boolean'

    def __eq__(self, other: object) -> bool:
        return self.__class__ == other.__class__

    def _formatter(self, value: Any) -> str:
        return str(value).lower()


NumberT = TypeVar('NumberT', int, float)


class Number(ConfigType[NumberT]):
    """Number class, base for Integer and Float.

    :param num_type: the type of number used for casting (i.e int, float)
    :param type_name: Type name to be used in the sample config file.
    :param min: Optional check that value is greater than or equal to min.
    :param max: Optional check that value is less than or equal to max.
    :param sample_min: Optional display value when generating config file,
        replacing min.
    :param sample_max: Optional display value when generating config file,
        replacing max.
    :param choices: Optional sequence of either valid values or tuples of valid
        values with descriptions.

    .. versionadded:: 3.14

    .. versionchanged:: 5.2

       The *choices* parameter will now accept a sequence of tuples, where each
       tuple is of form (*choice*, *description*)

    .. versionchanged:: 10.7.0

       Added sample_min and sample_max,
    """

    choices: collections.OrderedDict[NumberT, str | None] | None
    min: NumberT | None
    max: NumberT | None
    sample_min: str | None
    sample_max: str | None
    num_type: type[NumberT]

    def __init__(
        self,
        num_type: type[NumberT],
        type_name: str,
        min: NumberT | None = None,
        max: NumberT | None = None,
        choices: Any = None,
        sample_min: str | None = None,
        sample_max: str | None = None,
    ) -> None:
        super().__init__(type_name=type_name)

        if min is not None and max is not None and max < min:
            raise ValueError('Max value is less than min value')

        if choices is not None:
            if not all(isinstance(choice, tuple) for choice in choices):
                choices = [(choice, None) for choice in choices]

            self.choices = collections.OrderedDict(choices)
        else:
            self.choices = None

        invalid_choices = [
            c
            for c in self.choices or []
            if (min is not None and min > c) or (max is not None and max < c)
        ]
        if invalid_choices:
            raise ValueError(
                f"Choices {invalid_choices} are out of bounds [{min}..{max}]"
            )

        self.min = min
        self.max = max
        self.sample_min = sample_min
        self.sample_max = sample_max
        self.num_type = num_type

    def __call__(self, value: Any) -> NumberT | None:  # type: ignore[override]
        if not isinstance(value, self.num_type):
            s = str(value).strip()
            if s == '':
                return None
            value = self.num_type(value)

        num_value: NumberT = value
        if self.choices is None:
            if self.min is not None and num_value < self.min:
                raise ValueError(
                    f'Should be greater than or equal to {self.min:g}'
                )
            if self.max is not None and num_value > self.max:
                raise ValueError(
                    f'Should be less than or equal to {self.max:g}'
                )
        else:
            if num_value not in self.choices:
                raise ValueError(
                    f'Valid values are {self.choices!r}, but found '
                    f'{num_value:g}'
                )
        return num_value

    def __repr__(self) -> str:
        props = []
        if self.choices is not None:
            props.append(f"choices={list(self.choices.keys())!r}")
        else:
            if self.min is not None:
                props.append(f'min={self.min:g}')
            if self.max is not None:
                props.append(f'max={self.max:g}')

        if props:
            return self.__class__.__name__ + '({})'.format(', '.join(props))
        return self.__class__.__name__

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Number):
            return False
        return (
            (self.__class__ == other.__class__)
            and (self.min == other.min)
            and (self.max == other.max)
            and (
                {x for x in self.choices or []}
                == {x for x in other.choices or []}
                if self.choices and other.choices
                else self.choices == other.choices
            )
        )

    def _formatter(self, value: Any) -> str:
        return str(value)


class Integer(Number[int]):
    """Integer type.

    Converts value to an integer optionally doing range checking.
    If value is whitespace or empty string will return None.

    :param min: Optional check that value is greater than or equal to min.
    :param max: Optional check that value is less than or equal to max.
    :param type_name: Type name to be used in the sample config file.
    :param choices: Optional sequence of either valid values or tuples of valid
        values with descriptions.
    :param sample_min: Optional display value when generating config file,
        replacing min.
    :param sample_max: Optional display value when generating config file,
        replacing max.

    .. versionchanged:: 2.4
       The class now honors zero for *min* and *max* parameters.

    .. versionchanged:: 2.7
       Added *type_name* parameter.

    .. versionchanged:: 3.2
       Added *choices* parameter.

    .. versionchanged:: 3.16
       *choices* is no longer mutually exclusive with *min*/*max*. If those are
       supplied, all choices are verified to be within the range.

    .. versionchanged:: 5.2
       The *choices* parameter will now accept a sequence of tuples, where each
       tuple is of form (*choice*, *description*)

    .. versionchanged:: 10.7.0

       Added sample_min and sample_max,

    """

    def __init__(
        self,
        min: int | None = None,
        max: int | None = None,
        type_name: str = 'integer value',
        choices: Any = None,
        sample_min: str | None = None,
        sample_max: str | None = None,
    ) -> None:
        super().__init__(
            int,
            type_name,
            min=min,
            max=max,
            choices=choices,
            sample_min=sample_min,
            sample_max=sample_max,
        )


class Float(Number[float]):
    """Float type.

    :param min: Optional check that value is greater than or equal to min.
    :param max: Optional check that value is less than or equal to max.
    :param type_name: Type name to be used in the sample config file.

    .. versionchanged:: 2.7

       Added *type_name* parameter.

    .. versionchanged:: 3.14

       Added *min* and *max* parameters. If *choices* are also supplied, they
       must be within the range.
    """

    def __init__(
        self,
        min: float | None = None,
        max: float | None = None,
        type_name: str = 'floating point value',
    ) -> None:
        super().__init__(float, type_name, min=min, max=max)


class Port(Integer):
    """Port type

    Represents a L4 Port.

    :param min: Optional check that value is greater than or equal to min.
    :param max: Optional check that value is less than or equal to max.
    :param type_name: Type name to be used in the sample config file.
    :param choices: Optional sequence of either valid values or tuples of valid
        values with descriptions.

    .. versionadded:: 3.16

    .. versionchanged:: 5.2
       The *choices* parameter will now accept a sequence of tuples, where each
       tuple is of form (*choice*, *description*)
    """

    PORT_MIN: int = 0
    PORT_MAX: int = 65535

    def __init__(
        self,
        min: int | None = None,
        max: int | None = None,
        type_name: str = 'port',
        choices: Any = None,
    ) -> None:
        min = self.PORT_MIN if min is None else min
        max = self.PORT_MAX if max is None else max
        if min < self.PORT_MIN:
            raise ValueError(f'Min value cannot be less than {self.PORT_MIN}')
        if max > self.PORT_MAX:
            raise ValueError(f'Max value cannot be more than {self.PORT_MAX}')

        super().__init__(
            min=min, max=max, type_name=type_name, choices=choices
        )


T_item = TypeVar('T_item', default=str)


class List(ConfigType[list[T_item]]):
    """List type.

    Represent values of other (item) type, separated by commas.
    The resulting value is a list containing those values.

    List doesn't know if item type can also contain commas. To workaround this
    it tries the following: if the next part fails item validation, it appends
    comma and next item until validation succeeds or there is no parts left.
    In the later case it will signal validation error.

    :param item_type: Type of list items. Should be an instance of
        ``ConfigType``.
    :param bounds: if True, value should be inside "[" and "]" pair
    :param type_name: Type name to be used in the sample config file.
    :param min_length: Minimum number of items

    .. versionchanged:: 2.7

       Added *type_name* parameter.

    .. versionchanged:: 10.3.0

       Added *min_length* parameter.
    """

    item_type: ConfigType[T_item]

    def __init__(
        self,
        item_type: ConfigType[T_item] | None = None,
        bounds: bool = False,
        type_name: str = 'list value',
        min_length: int = 0,
    ) -> None:
        super().__init__(type_name=type_name)

        if item_type is None:
            item_type = cast(ConfigType[T_item], String())

        if not callable(item_type):
            raise TypeError('item_type must be callable')
        self.item_type = item_type
        self.bounds = bounds
        self.min_length = min_length

    def __call__(self, value: Any) -> list[T_item]:
        if isinstance(value, (list, tuple)):
            return list(map(self.item_type, value))

        s = value.strip().rstrip(',')
        if self.bounds:
            if not s.startswith('['):
                raise ValueError('Value should start with "["')
            if not s.endswith(']'):
                raise ValueError('Value should end with "]"')
            s = s[1:-1]
        if s:
            values = s.split(',')
        else:
            values = []

        if not values:
            if self.min_length > 0:
                raise ValueError(
                    'Length should be greater than or equal to %g',
                    self.min_length,
                )
            return []

        result: list[T_item] = []
        while values:
            value = values.pop(0)
            while True:
                first_error = None
                try:
                    validated_value = self.item_type(value.strip())
                    break
                except ValueError as e:
                    if not first_error:
                        first_error = e
                    if len(values) == 0:
                        raise first_error

                value += ',' + values.pop(0)

            result.append(validated_value)

        if self.min_length and len(result) < self.min_length:
            raise ValueError(
                'Length should be greater than or equal to %g', self.min_length
            )

        return result

    def __repr__(self) -> str:
        return f'List of {self.item_type!r}'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, List):
            return False
        return (self.__class__ == other.__class__) and (
            self.item_type == other.item_type
        )

    def _formatter(self, value: Any) -> str:
        fmtstr = '[{}]' if self.bounds else '{}'
        if isinstance(value, str):
            return fmtstr.format(value)
        if isinstance(value, list):
            value = [self.item_type._formatter(v) for v in value]
            return fmtstr.format(','.join(value))
        return fmtstr.format(self.item_type._formatter(value))


class Range(ConfigType[range]):
    """Range type.

    Represents a range of integers. A range is identified by an integer both
    sides of a '-' character. Negatives are allowed. A single number is also a
    valid range.

    :param min: Optional check that lower bound is greater than or equal to
        min.
    :param max: Optional check that upper bound is less than or equal to max.
    :param inclusive: True if the right bound is to be included in the range.
    :param type_name: Type name to be used in the sample config file.

    .. versionadded:: 3.18
    """

    def __init__(
        self,
        min: int | None = None,
        max: int | None = None,
        inclusive: bool = True,
        type_name: str = 'range value',
    ) -> None:
        super().__init__(type_name)
        self.min = min
        self.max = max
        self.inclusive = inclusive

    def __call__(self, value: Any) -> range:
        value = str(value)
        num = "0|-?[1-9][0-9]*"
        m = re.match(f"^({num})(?:-({num}))?$", value)
        if not m:
            raise ValueError(f'Invalid Range: {value}')
        left = int(m.group(1))
        right = int(left if m.group(2) is None else m.group(2))

        if left < right:
            left = cast(int, Integer(min=self.min)(left))
            right = cast(int, Integer(max=self.max)(right))
            step = 1
        else:
            left = cast(int, Integer(max=self.max)(left))
            right = cast(int, Integer(min=self.min)(right))
            step = -1
        if self.inclusive:
            right += step
        return range(left, right, step)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Range):
            return False
        return (
            (self.__class__ == other.__class__)
            and (self.min == other.min)
            and (self.max == other.max)
        )

    def _formatter(self, value: Any) -> str:
        return str(value)


class Dict(ConfigType[dict[str, T_item]]):
    """Dictionary type.

    Dictionary type values are key:value pairs separated by commas.
    The resulting value is a dictionary of these key/value pairs.
    Type of dictionary key is always string, but dictionary value
    type can be customized.

    :param value_type: type of values in dictionary
    :param bounds: if True, value should be inside "{" and "}" pair
    :param type_name: Type name to be used in the sample config file.
    :param key_value_separator: Separate character between key and value
    :param min_length: Minimum number of items
    :param key_choices: Optional sequence of valid keys

    .. versionchanged:: 2.7

       Added *type_name* parameter.

    .. versionchanged:: 9.5

        Added *key_value_separator* parameter.

    .. versionchanged:: 10.2.0

       Added *min_length* parameter.

    .. versionchanged:: 10.9.0

       Added *key_choices* parameter.
    """

    value_type: ConfigType[T_item]

    def __init__(
        self,
        value_type: ConfigType[T_item] | None = None,
        bounds: bool = False,
        type_name: str = 'dict value',
        key_value_separator: str = ':',
        min_length: int = 0,
        key_choices: Iterable[str] | None = None,
    ) -> None:
        super().__init__(type_name=type_name)

        if value_type is None:
            value_type = cast(ConfigType[T_item], String())

        if not callable(value_type):
            raise TypeError('value_type must be callable')

        if key_value_separator == ',':
            raise TypeError('key_value_separator should not be \',\'')

        self.value_type = value_type
        self.bounds = bounds
        self.key_value_separator = key_value_separator
        self.min_length = min_length
        self.key_choices = key_choices

    def __call__(self, value: Any) -> dict[str, T_item]:
        if isinstance(value, dict):
            return value

        result: dict[str, T_item] = {}
        s = value.strip()

        if self.bounds:
            if not s.startswith('{'):
                raise ValueError('Value should start with "{"')
            if not s.endswith('}'):
                raise ValueError('Value should end with "}"')
            s = s[1:-1]

        if s == '':
            if self.min_length > 0:
                raise ValueError(
                    'Length should be greater than or equal to %g',
                    self.min_length,
                )
            return result

        pairs = s.split(',')
        while pairs:
            pair = pairs.pop(0)

            while True:
                first_error = None
                try:
                    key_value = pair.split(self.key_value_separator, 1)

                    if len(key_value) < 2:
                        raise ValueError(
                            f'Value should be '
                            f'NAME{self.key_value_separator}VALUE pairs '
                            'separated by ","'
                        )

                    key, value = key_value
                    key = key.strip()
                    value = value.strip()

                    if (
                        self.key_choices is not None
                        and key not in self.key_choices
                    ):
                        raise ValueError(
                            f'Valid key values are {self.key_choices!r}, but '
                            f'found {key}'
                        )

                    value = self.value_type(value)
                    break
                except ValueError as e:
                    if not first_error:
                        first_error = e
                    if not pairs:
                        raise first_error

                pair += ',' + pairs.pop(0)

            if key == '':
                raise ValueError('Key name should not be empty')

            if key in result:
                raise ValueError(f'Duplicate key {key}')

            result[key] = value

        if self.min_length and len(result) < self.min_length:
            raise ValueError(
                'Length should be greater than or equal to %g', self.min_length
            )

        return result

    def __repr__(self) -> str:
        return f'Dict of {self.value_type!r}'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Dict):
            return False
        return (self.__class__ == other.__class__) and (
            self.value_type == other.value_type
        )

    def _formatter(self, value: Any) -> str:
        sorted_items = sorted(value.items(), key=operator.itemgetter(0))
        return ','.join(['{}:{}'.format(*i) for i in sorted_items])


class IPAddress(ConfigType[str]):
    """IP address type

    Represents either ipv4 or ipv6. Without specifying version parameter both
    versions are checked

    :param version: defines which version should be explicitly checked (4 or 6)
    :param type_name: Type name to be used in the sample config file.

    .. versionchanged:: 2.7

       Added *type_name* parameter.
    """

    version_checker: Callable[[str], None]

    def __init__(
        self,
        version: int | None = None,
        type_name: str = 'IP address value',
    ) -> None:
        super().__init__(type_name=type_name)
        version_checkers: dict[int | None, Callable[[str], None]] = {
            None: self._check_both_versions,
            4: self._check_ipv4,
            6: self._check_ipv6,
        }

        version_checker = version_checkers.get(version)
        if version_checker is None:
            raise TypeError(f"{version} is not a valid IP version.")
        self.version_checker = version_checker

    def __call__(self, value: Any) -> str:
        str_value: str = str(value)
        if not str_value:
            raise ValueError("IP address cannot be an empty string")
        self.version_checker(str_value)
        return str_value

    def __repr__(self) -> str:
        return "IPAddress"

    def __eq__(self, other: object) -> bool:
        return self.__class__ == other.__class__

    def _check_ipv4(self, address: str) -> None:
        if not netaddr.valid_ipv4(address, netaddr.core.INET_PTON):
            raise ValueError(f"{address} is not an IPv4 address")

    def _check_ipv6(self, address: str) -> None:
        if not netaddr.valid_ipv6(address, netaddr.core.INET_PTON):
            raise ValueError(f"{address} is not an IPv6 address")

    def _check_both_versions(self, address: str) -> None:
        if not (
            netaddr.valid_ipv4(address, netaddr.core.INET_PTON)
            or netaddr.valid_ipv6(address, netaddr.core.INET_PTON)
        ):
            raise ValueError(f"{address} is not IPv4 or IPv6 address")

    def _formatter(self, value: Any) -> str:
        return cast(str, value)


class Hostname(ConfigType[str]):
    """Host domain name type.

    A hostname refers to a valid DNS or hostname. It must not be longer than
    253 characters, have a segment greater than 63 characters, nor start or
    end with a hyphen.

    :param type_name: Type name to be used in the sample config file.
    """

    HOSTNAME_REGEX = '(?!-)[A-Z0-9-]{1,63}(?<!-)$'

    def __init__(self, type_name: str = 'hostname value') -> None:
        super().__init__(type_name=type_name)

    def __call__(self, value: Any, regex: str = HOSTNAME_REGEX) -> str:
        """Check hostname is valid.

        Ensures that each segment
        - Contains at least one character and a maximum of 63 characters
        - Consists only of allowed characters: letters (A-Z and a-z),
          digits (0-9), and hyphen (-)
        - Ensures that the final segment (representing the top level domain
          name) contains at least one non-numeric character
        - Does not begin or end with a hyphen
        - maximum total length of 253 characters

        For more details , please see: http://tools.ietf.org/html/rfc1035,
        https://www.ietf.org/rfc/rfc1912, and
        https://tools.ietf.org/html/rfc1123
        """

        if len(value) == 0:
            raise ValueError("Cannot have an empty hostname")
        if len(value) > 253:
            raise ValueError(
                f"hostname is greater than 253 characters: {value}"
            )
        if value.endswith("."):
            value = value[:-1]
        allowed = re.compile(regex, re.IGNORECASE)
        if not re.search('[a-zA-Z-]', value.split(".")[-1]):
            raise ValueError(
                f'{value} contains no non-numeric characters in the '
                'top-level domain part of the host name and is '
                'invalid'
            )
        if any((not allowed.match(x)) for x in value.split(".")):
            raise ValueError(f"{value} is an invalid hostname")
        return cast(str, value)

    def __repr__(self) -> str:
        return 'Hostname'

    def __eq__(self, other: object) -> bool:
        return self.__class__ == other.__class__

    def _formatter(self, value: Any) -> str:
        return cast(str, value)


class HostAddress(ConfigType[str]):
    """Host Address type.

    Represents both valid IP addresses and valid host domain names
    including fully qualified domain names.
    Performs strict checks for both IP addresses and valid hostnames,
    matching the opt values to the respective types as per RFC1912.

    :param version: defines which version should be explicitly checked (4 or 6)
        in case of an IP address
    :param type_name: Type name to be used in the sample config file.
    """

    def __init__(
        self,
        version: int | None = None,
        type_name: str = 'host address value',
    ) -> None:
        """Check for valid version in case an IP address is provided"""

        super().__init__(type_name=type_name)
        self.ip_address = IPAddress(version, type_name)
        self.hostname = Hostname('localhost')

    def __call__(self, value: Any) -> str:
        """Checks if is a valid IP/hostname.

        If not a valid IP, makes sure it is not a mistyped IP before
        performing checks for it as a hostname.

        """

        try:
            value = self.ip_address(value)
        except ValueError:
            try:
                value = self.hostname(value)
            except ValueError:
                raise ValueError(f"{value} is not a valid host address")
        return cast(str, value)

    def __repr__(self) -> str:
        return 'HostAddress'

    def __eq__(self, other: object) -> bool:
        return self.__class__ == other.__class__

    def _formatter(self, value: Any) -> str:
        return cast(str, value)


class HostDomain(HostAddress):
    """Host Domain type.

    Like HostAddress with the support of _ character.

    :param version: defines which version should be explicitly checked (4 or 6)
        in case of an IP address
    :param type_name: Type name to be used in the sample config file.
    """

    # DOMAIN_REGEX is HOSTNAME_REGEX with the _ character added
    DOMAIN_REGEX = '(?!-)[A-Z0-9-_]{1,63}(?<!-)$'

    def __init__(
        self,
        version: int | None = None,
        type_name: str = 'host domain value',
    ) -> None:
        """Check for valid version in case an IP address is provided"""

        super().__init__(version=version, type_name=type_name)

    def __call__(self, value: Any) -> str:
        """Checks if is a valid IP/hostname.

        If not a valid IP, makes sure it is not a mistyped IP before
        performing checks for it as a hostname.

        """

        try:
            value = super().__call__(value)
        except ValueError:
            # Check if domain is valid
            # Add support of underscore
            # https://www.ietf.org/rfc/rfc1912,
            # http://domainkeys.sourceforge.net/underscore.html
            # https://bugs.launchpad.net/oslo.config/+bug/1892044
            try:
                value = self.hostname(value, regex=self.DOMAIN_REGEX)
            except ValueError:
                raise ValueError(f"{value} is not a valid host address")
        return cast(str, value)

    def __repr__(self) -> str:
        return 'HostDomain'


class URI(ConfigType[str]):
    """URI type

    Represents URI. Value will be validated as RFC 3986.

    :param max_length: Optional integer. If a positive value is specified, a
        maximum length of an option value must be less than or equal to this
        parameter. Otherwise no length check will be done.
    :param schemes: List of valid schemes.
    :param type_name: Type name to be used in the sample config file.

    .. versionchanged:: 3.14
       Added *max_length* parameter.
    .. versionchanged:: 3.18
       Added *schemes* parameter.
    """

    def __init__(
        self,
        max_length: int | None = None,
        schemes: Iterable[str] | None = None,
        type_name: str = 'uri value',
    ) -> None:
        super().__init__(type_name=type_name)
        self.max_length = max_length
        self.schemes = schemes

    def __call__(self, value: Any) -> str:
        uri = rfc3986.uri_reference(value)
        validator = (
            rfc3986.validators.Validator()
            .require_presence_of(
                'scheme',
                'host',
            )
            .check_validity_of(
                'scheme',
                'host',
                'path',
            )
        )
        if self.schemes:
            validator = validator.allow_schemes(*self.schemes)
        try:
            validator.validate(uri)
        except rfc3986.exceptions.RFC3986Exception as exc:
            raise ValueError(exc)

        if self.max_length is not None and len(value) > self.max_length:
            raise ValueError(
                f"Value {value!r} exceeds maximum length {self.max_length}"
            )

        return cast(str, value)

    def __repr__(self) -> str:
        return 'URI'

    def __eq__(self, other: object) -> bool:
        to_compare = ['__class__', 'max_length', 'schemes']
        unset = object()
        my_values = tuple(getattr(self, name, unset) for name in to_compare)
        other_values = tuple(
            getattr(other, name, unset) for name in to_compare
        )
        return my_values == other_values

    def _formatter(self, value: Any) -> str:
        return cast(str, value)
