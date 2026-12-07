"""The port map and the software-engineering gate (icon portmap, icon quality)."""
import json
import shutil
import subprocess
import unittest

from harness.config import Solve
from tests import support
from verification import ledger
from extensions.port import portmap, quality

FORTRAN = """MODULE mo_demo
  IMPLICIT NONE
  INTERFACE
    SUBROUTINE external_decl(x)   ! a declaration, not code
      REAL :: x
    END SUBROUTINE external_decl
  END INTERFACE
CONTAINS
  SUBROUTINE advect(a)
    REAL, INTENT(inout) :: a
    a = a + 1.0
  END SUBROUTINE advect
  PURE REAL(wp) FUNCTION density(t, s)
    REAL(wp), INTENT(in) :: t, s
    density = 1000.0 + t - s
  END FUNCTION density
  RECURSIVE SUBROUTINE mix(b)
    REAL :: b
  END SUBROUTINE mix
END MODULE mo_demo
"""
BIND_FORTRAN = """MODULE mo_bind
  USE iso_c_binding
CONTAINS
  REAL(c_double) FUNCTION named(a) BIND(C, name='icon_named')
    REAL(c_double), VALUE :: a
    named = a
  END FUNCTION named
  REAL(c_double) FUNCTION defaulted(a) bind(c)
    REAL(c_double), VALUE :: a
    defaulted = a
  END FUNCTION defaulted
  REAL(c_double) FUNCTION continued(a) &
      BIND(C, NAME="Icon_Continued")
    REAL(c_double), VALUE :: a
    continued = a
  END FUNCTION continued
END MODULE mo_bind
"""
CXX = """#include <stdexcept>
namespace port {
// The real thing.
void advect(double& a) {
  a = a + 1.0;
}
double density(double t, double s) {
  // TODO: equation of state
  throw std::logic_error("not implemented");
}
}  // namespace port
"""


class PortMapTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        (self.root / 'icon' / 'src' / 'ocean').mkdir(parents=True)
        (self.root / 'icon' / 'src' / 'ocean' / 'mo_demo.f90').write_text(
            FORTRAN)
        (self.root / 'port').mkdir()
        (self.root / 'port' / 'demo.cpp').write_text(CXX)

    def tearDown(self):
        support.remove(self.root)

    def map(self, **entries):
        return {'fortran-dirs': ['src/ocean'],
                'cxx-dirs': [str(self.root / 'port')], 'entries': entries}

    def test_inventory_skips_interfaces(self):
        found = portmap.inventory([self.root / 'icon' / 'src' / 'ocean'])
        self.assertEqual(sorted(found), ['mo_demo::advect', 'mo_demo::density',
                                         'mo_demo::mix'])

    def test_unmapped_stub_and_unapproved_exclusion_fail(self):
        data = self.map(**{
            'mo_demo::advect': {'status': 'ported', 'cxx': 'port::advect',
                                'test': 't'},
            'mo_demo::density': {'status': 'ported', 'cxx': 'density',
                                 'test': 't'}})
        result = portmap.check(data, self.root / 'icon')
        self.assertFalse(result['passed'])
        text = '\n'.join(result['problems'])
        self.assertIn('mo_demo::mix: not in the port map', text)
        self.assertIn('mo_demo::density: density', text)
        self.assertIn('stub', text)
        self.assertNotIn('mo_demo::advect', text)
        data['entries']['mo_demo::mix'] = {'status': 'excluded',
                                           'reason': 'dead code'}
        result = portmap.check(data, self.root / 'icon')
        self.assertIn('not in solve.json port.excluded-approved',
                      '\n'.join(result['problems']))

    def test_complete_map_passes(self):
        (self.root / 'port' / 'demo.cpp').write_text(CXX.replace(
            '// TODO: equation of state\n  throw std::logic_error('
            '"not implemented");', 'return 1000.0 + t - s;').replace(
            'return 1000.0 + t - s;', 'const double rho = 1000.0 + t - s;\n'
            '  return rho;'))
        data = self.map(**{
            'mo_demo::advect': {'status': 'ported', 'cxx': 'advect',
                                'test': 't'},
            'mo_demo::density': {'status': 'ported', 'cxx': 'density',
                                 'test': 't'},
            'mo_demo::mix': {'status': 'excluded', 'reason': 'empty in '
                             'Fortran'}})
        result = portmap.check(data, self.root / 'icon',
                               approved=['mo_demo::mix'])
        self.assertTrue(result['passed'], result['problems'])
        self.assertEqual(result['counts']['ported'], 2)

    @unittest.skipUnless(shutil.which('gcc') and shutil.which('nm'),
                         'gcc and nm needed')
    def test_port_that_links_the_fortran_fails(self):
        # A "port" that calls the original through bind(C) still defines the
        # Fortran procedure in the executable; gfortran mangles it like this.
        obj = self.root / 'fortran.o'
        src = self.root / 'f.c'
        src.write_text('void __mo_demo_MOD_advect(double *a) { *a += 1; }\n')
        subprocess.run(['gcc', '-c', str(src), '-o', str(obj)], check=True)
        data = self.map(**{'mo_demo::advect': {'status': 'ported',
                                               'cxx': 'advect', 'test': 't'}})
        result = portmap.check(data, self.root / 'icon', executable=obj)
        self.assertIn('mo_demo::advect: the executable still defines or',
                      '\n'.join(result['problems']))

    def test_bind_c_labels_are_inventoried(self):
        (self.root / 'icon' / 'src' / 'ocean' / 'mo_bind.f90').write_text(
            BIND_FORTRAN)
        found = portmap.bindings([self.root / 'icon' / 'src' / 'ocean'])
        self.assertEqual(found, {'mo_bind::named': 'icon_named',
                                 'mo_bind::defaulted': 'defaulted',
                                 'mo_bind::continued': 'Icon_Continued'})

    @unittest.skipUnless(shutil.which('gcc') and shutil.which('nm'),
                         'gcc and nm needed')
    def test_port_that_links_a_bind_c_alias_fails(self):
        (self.root / 'icon' / 'src' / 'ocean' / 'mo_bind.f90').write_text(
            BIND_FORTRAN)
        (self.root / 'port' / 'bind.cpp').write_text(
            'double named(double a) { return a * 2.0; }\n'
            'double defaulted(double a) { return a * 3.0; }\n'
            'double continued(double a) { return a * 4.0; }\n')
        obj = self.root / 'fortran.o'
        src = self.root / 'f.c'
        # The Fortran originals, linked under their binding labels.
        src.write_text('double icon_named(double a) { return a; }\n'
                       'double Icon_Continued(double a) { return a; }\n')
        subprocess.run(['gcc', '-c', str(src), '-o', str(obj)], check=True)
        entries = {f'mo_bind::{n}': {'status': 'ported', 'cxx': n,
                                     'test': 't'}
                   for n in ('named', 'defaulted', 'continued')}
        data = self.map(**entries)
        text = '\n'.join(portmap.check(data, self.root / 'icon',
                                       executable=obj)['problems'])
        self.assertIn('mo_bind::named: the executable still defines', text)
        self.assertIn('icon_named', text)
        self.assertIn('mo_bind::continued: the executable still defines',
                      text)
        self.assertNotIn('mo_bind::defaulted', text)

    def test_call_sites_shared_symbols_and_ignored_params_fail(self):
        (self.root / 'port' / 'demo.cpp').write_text(
            'void caller() { if (never_defined(3)) { return; } }\n'
            'double density(double t, double s) { int unused = 0; '
            '(void)unused; return 1.0; }\n')
        data = self.map(**{
            'mo_demo::advect': {'status': 'ported', 'cxx': 'never_defined'},
            'mo_demo::mix': {'status': 'ported', 'cxx': 'caller'},
            'mo_demo::density': {'status': 'ported', 'cxx': 'caller'}})
        text = '\n'.join(portmap.check(data, self.root / 'icon')['problems'])
        self.assertIn('never_defined is not defined', text)
        self.assertIn('one C++ function per Fortran procedure', text)
        data['entries']['mo_demo::density'] = {'status': 'ported',
                                               'cxx': 'density'}
        text = '\n'.join(portmap.check(data, self.root / 'icon')['problems'])
        self.assertIn('ignores all of its parameters', text)

    def test_missing_definition_fails(self):
        data = self.map(**{'mo_demo::advect': {'status': 'ported',
                                               'cxx': 'nowhere'}})
        result = portmap.check(data, self.root / 'icon')
        self.assertIn('mo_demo::advect: nowhere is not defined',
                      '\n'.join(result['problems']))

    def test_empty_map_fails(self):
        result = portmap.check({}, self.root / 'icon')
        self.assertFalse(result['passed'])

    def test_skeleton(self):
        data = portmap.skeleton(self.root / 'icon', ['src/ocean'])
        self.assertEqual(len(data['entries']), 3)
        self.assertFalse(portmap.check(data, self.root / 'icon')['passed'])


class QualityTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def solve(self, cfg):
        data = json.loads((self.root / 'solve.json').read_text())
        data['quality'] = cfg
        (self.root / 'solve.json').write_text(json.dumps(data))
        return Solve.load(self.root)

    def names(self, result):
        return {n: ok for n, ok, _ in result['checks']}

    def test_empty_block_fails(self):
        result = quality.run(self.solve({}))
        self.assertFalse(result['passed'])
        self.assertEqual(self.names(result), {'commands': False,
                                              'coverage': False,
                                              'port map': False})

    def test_commands_and_coverage(self):
        solve = self.solve({
            'required': ['commands', 'coverage'],
            'commands': [{'name': 'ok', 'cmd': 'true'},
                         {'name': 'tool', 'cmd': 'no-such-tool-xyz'}],
            'coverage': {'cmd': 'echo "lines: 72.5% (100 out of 138)"',
                         'min-line-pct': 80}})
        result = quality.run(solve)
        names = self.names(result)
        self.assertTrue(names['ok'])
        self.assertFalse(names['tool'])
        self.assertFalse(names['coverage'])
        self.assertFalse(result['passed'])
        record = ledger.find(solve, result['ledger_id'])
        self.assertEqual(record['kind'], 'quality')
        self.assertFalse(record['passed'])

    def test_unreadable_coverage_fails(self):
        result = quality.run(self.solve({
            'required': ['coverage'],
            'coverage': {'cmd': 'echo done', 'min-line-pct': 1}}))
        self.assertFalse(self.names(result)['coverage'])


if __name__ == '__main__':
    unittest.main()
