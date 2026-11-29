"""Provider boolean variants must not hide usable controls or expose passwords."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import win_bridge as w
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/desktop-select/scripts'))
import provider_security


class VariantElement:
    property = w.Element.property

    def __init__(self, values):
        self.values = values
        self.reads = []

    def call(self, slot, argtypes, property_id, ignore_default, pointer):
        if slot != 11 or ignore_default is not True:
            raise AssertionError('one current-property read preserving unknowns is required')
        self.reads.append(property_id)
        variant = pointer._obj
        variant.vt, value = self.values.get(property_id, (0, 0))
        field = {3: 'i4', 19: 'ui4', 20: 'i8', 11: 'boolean', 5: 'r8'}.get(variant.vt)
        if field:
            setattr(variant, field, value)


class BooleanPropertyTests(unittest.TestCase):
    def setUp(self):
        self.automation = object.__new__(w.UIA)
        ole = patch.object(w, 'oleaut32')
        self.ole = ole.start()
        self.addCleanup(ole.stop)

    def test_integer_flags_do_not_misclassify_an_ordinary_enabled_field_as_protected(self):
        # Before normalization, `0 is not False` marks this ordinary field
        # protected and `1 is True` hides its supported ValuePattern.
        for vt in (3, 19):
            with self.subTest(vt=vt):
                element = VariantElement({30019: (vt, 0), 30010: (vt, 1),
                                          30022: (vt, 0), 30043: (vt, 1), 30046: (vt, 0)})
                self.assertFalse(self.automation.secure(element))
                self.assertIs(element.property(30010), True)
                self.assertIs(element.property(30022), False)
                self.assertIn('SetValue', self.automation.actions(element))

    def test_documented_boolean_flags_accept_only_binary_32_bit_integers(self):
        # Current readers use focus, availability, read-only, scroll and
        # selection flags. None of these are enum-valued properties.
        properties = (30008, 30009, 30010, 30019, 30022,
                      30027, 30028, 30029, 30030, 30031, 30032, 30033,
                      30034, 30035, 30036, 30037, 30038, 30039, 30040,
                      30041, 30042, 30043, 30044, 30046, 30058, 30079, 30090, 30149)
        for property_id in properties:
            for vt in (3, 19):
                for value in (0, 1):
                    with self.subTest(property_id=property_id, vt=vt, value=value):
                        element = VariantElement({property_id: (vt, value)})
                        self.assertIs(element.property(property_id), value == 1)
                        self.assertEqual(element.reads, [property_id])

    def test_nonbinary_or_wrong_type_boolean_is_unknown(self):
        for vt, value in ((3, -1), (3, 2), (19, 2), (19, 0xffffffff),
                          (20, 0), (20, 1), (5, 0.0), (5, 1.0), (8, 0), (13, 0), (0, 0)):
            for property_id in (30010, 30019, 30046, 30079):
                with self.subTest(vt=vt, value=value, property_id=property_id):
                    element = VariantElement({property_id: (vt, value)})
                    self.assertIsNone(element.property(property_id))

    def test_unknown_or_true_password_flags_remain_protected_without_reading_text(self):
        class CompatibleUIA(w.UIA):
            def secure(self, element):
                return provider_security.secure(w, self, element)

        for reader in (self.automation, object.__new__(CompatibleUIA)):
            for vt, value in ((11, -1), (3, 1), (19, 1), (3, 2), (19, 2),
                              (8, 0), (13, 0), (0, 0)):
                with self.subTest(reader=type(reader).__name__, vt=vt, value=value):
                    element = VariantElement({30019: (vt, value), 30043: (3, 1), 30003: (3, 50004)})
                    self.assertTrue(reader.secure(element))
                    self.assertIsNone(reader.value(element))
                    self.assertEqual(reader.actions(element), [])
                    self.assertIn(30019, element.reads)
                    # The compatibility reader may inspect ControlType when
                    # IsPassword is unknown. It must not read value/name or
                    # even ValuePattern availability for this protected field.
                    self.assertLessEqual(set(element.reads), {30019, 30003})
                    if (vt, value) in ((11, -1), (3, 1), (19, 1)):
                        self.assertEqual(set(element.reads), {30019})

    def test_native_variant_bool_behavior_is_unchanged(self):
        for value, expected in ((0, False), (-1, True), (1, True)):
            for property_id in (30010, 30019, 30079):
                with self.subTest(property_id=property_id, value=value):
                    element = VariantElement({property_id: (11, value)})
                    self.assertIs(element.property(property_id), expected)

    def test_enum_counts_ids_and_unknown_property_numbers_stay_integers(self):
        for property_id in (30002, 30003, 30020, 30062, 30063, 30064, 30065,
                            30070, 30075, 30076, 30083, 30086, 30095, 30096, 39999):
            for vt in (3, 19):
                for value in (0, 1, 2, 50004):
                    with self.subTest(property_id=property_id, vt=vt, value=value):
                        element = VariantElement({property_id: (vt, value)})
                        actual = element.property(property_id)
                        self.assertIs(type(actual), int)
                        self.assertEqual(actual, value)

    def test_one_property_read_and_variant_cleanup_even_for_unknown_values(self):
        for value in (0, 1, 2):
            self.ole.VariantClear.reset_mock()
            element = VariantElement({30010: (3, value)})
            element.property(30010)
            self.assertEqual(element.reads, [30010])
            self.ole.VariantClear.assert_called_once()


if __name__ == '__main__':
    unittest.main()
