"""Rust: the pins of Cargo.toml and rust-toolchain.toml, and the Rust tests listed for a pin."""
import unittest

import test_check_pin_tests as base

mod = base.mod
REV = 'ab12' * 10
CARGO = f'''\
[package]
name = "x"
version = "9.9.9"
rust-version = "1.85.0"
[dependencies]
serde = "1.0.200"
rand = {{ version = "= 0.8.5", features = ["std"] }}
caret = "^3.3.3"
range = ">=4.4.4, <5"
minor = "0.7"
forked = {{ git = "https://example.com/f", rev = "{REV}" }}
tagged = {{ git = "https://example.com/t", tag = "v2.3.4" }}
[dev-dependencies.insta]
version = "1.39.0"
[build-dependencies]
cc = "1.0.99"
[workspace.dependencies]
tokio = {{ version = "=1.38.0" }}
[target.'cfg(unix)'.dependencies]
nix = "0.29.0"
[patch.crates-io]
libc = {{ git = "https://example.com/l", rev = "0123abc" }}
'''
FULL = {'1.0.200', '0.8.5', REV, '2.3.4', '1.39.0', '1.0.99', '1.38.0', '0.29.0', '0123abc'}
READ = 'let m = std::fs::read_to_string("Cargo.toml").unwrap();'
UNIT = '''\
const SHIPPED: &str = "1.0.200";
fn quote<'a>(x: &'a str) -> char { '"' }
/* #[cfg(test)] mod no { /* } */ */
#[cfg(test)]
#[allow(dead_code)]
mod tests {
    const OPEN: &str = r#"}"}"#; // }
    const M: &str = include_str!("../Cargo.toml");
    #[test]
    fn pinned() {
        assert!(M.contains(r#"serde = "1.0.200""#));
    }
}
const AFTER: &str = "1.0.200";
'''


class RustPins(unittest.TestCase):
    def test_cargo_dependency_tables(self):
        self.assertEqual(mod.source_kind('crates/a/Cargo.toml'), 'Cargo.toml')
        self.assertEqual(mod.manifest_pins('Cargo.toml', CARGO), FULL)
        self.assertEqual(mod.manifest_pins('Cargo.toml', 'dependencies = 1\ntarget = []\n[patch]\nx = "1.2.3"\n'), set())

    def test_toolchain_channels(self):
        self.assertEqual(mod.source_kind('rust-toolchain.toml'), 'rust-toolchain.toml')
        for channel, want in (('1.90.0', {'1.90.0'}), ('1.90', {'1.90'}), ('nightly-2026-01-02', {'nightly-2026-01-02'}),
                              ('1.90.0-x86_64-unknown-linux-gnu', {'1.90.0'}), ('stable', set())):
            with self.subTest(channel=channel):
                self.assertEqual(mod.manifest_pins('rust-toolchain.toml', f'[toolchain]\nchannel = "{channel}"\n'), want)

    def test_invalid_toml_cannot_be_screened(self):
        for kind in ('Cargo.toml', 'rust-toolchain.toml'):
            with self.assertRaises(mod.CannotScreen):
                mod.manifest_pins(kind, '[dependencies')


class RustTests(unittest.TestCase):
    def listed(self, *lines, literals=None, path='tests/pins.rs'):
        found = mod.findings(base.diff(path, *lines), {base.SHA}, None, literals or {'Cargo.toml': FULL})
        return [line for _, line, _ in found]

    def test_a_crate_version_is_listed_where_the_file_reads_the_manifest(self):
        for line in ('assert!(m.contains("serde = \\"1.0.200\\""));', 'assert!(m.contains(r#"serde = "1.0.200""#));',
                     '#[case("1.0.200")]', "fn f<'a>(x: &'a str) { g('\"', \"1.0.200\") }"):
            with self.subTest(line=line):
                self.assertEqual(self.listed(READ, line), [2])
                self.assertEqual(self.listed(line), [])
        self.assertEqual(self.listed(READ, '// was "1.0.200"', 'let n = "11.0.200";'), [])

    def test_each_standard_read_couples_the_file(self):
        for read in ('fs::read("Cargo.toml")', 'use std::fs::{self, read}; read("Cargo.toml")', 'include_bytes!("../Cargo.toml")',
                     'File::open("Cargo.toml")', 'include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml"))'):
            with self.subTest(read=read):
                self.assertEqual(self.listed(read, 'let v = "1.0.200";'), [2])

    def test_a_string_over_several_lines_is_one_statement(self):
        self.assertEqual(self.listed(READ, 'assert!(m.contains(r#"[dependencies]', 'serde = "1.0.200"', '"#));',
                                     'let v = "0.8.5";'), [2, 5])

    def test_workflow_assertions(self):
        read = 'let wf = fs::read_to_string(root.join(".github").join("workflows").join("ci.yml")).unwrap();'
        for line, want in ((f'assert!(wf.contains("{base.SHA}"));', [2]),
                           ('assert_eq!(step["uses"], "actions/checkout");', [2]),
                           ('assert!(Regex::new(r"@[0-9a-f]{40}").unwrap().is_match(&wf));', [2]),
                           ('assert!(!Regex::new(r"@[0-9a-f]{40}").unwrap().is_match(&wf));', []),
                           ('assert_eq!(step["uses"], other["uses"], "pins o/claim@v2");', []),
                           ('assert!(ok(&wf), "pins o/claim@v2");', []),
                           ('assert_ne!(step["uses"], "actions/checkout");', [])):
            with self.subTest(line=line):
                self.assertEqual(self.listed(read, line), want)

    def test_test_module_lines(self):
        self.assertEqual(mod.cfg_test_lines(UNIT), set(range(6, 14)))
        for cfg, want in (('all(test, not(loom))', {2, 3}), ('not(test)', set()), ('any(feature = "std", test)', set()),
                          ('feature = "test"', set())):
            with self.subTest(cfg=cfg):
                self.assertEqual(mod.cfg_test_lines(f'#[cfg({cfg})]\npub(crate) mod t {{\n}}\nfn f() {{}}\n'), want)

    def test_an_unclosed_module_or_comment_runs_to_the_end(self):
        self.assertEqual(mod.cfg_test_lines('#[cfg(test)] mod t {\n /* }'), {1, 2})

    def test_a_module_in_its_own_file_is_a_test_file(self):
        for path, want in (('src/tests.rs', True), ('src/lexer_tests.rs', True), ('src/contests.rs', False)):
            self.assertEqual(mod.is_test_file(path), want, path)


class RustMain(unittest.TestCase):
    run_main = base.Main.run_main

    def test_only_the_test_module_of_a_source_file_is_listed(self):
        diff = base.added('src/lib.rs', UNIT) + base.added('src/plain.rs', 'fn f() { g("x") }')
        code, out, err, calls = self.run_main(diff, {'Cargo.toml': CARGO}, {'src/lib.rs': UNIT})
        self.assertEqual((code, out), (1, ['src/lib.rs:11: assert!(M.contains(r#"serde = "1.0.200""#));']), err)
        self.assertEqual(sum('contents/' in call[1] for call in calls), 1)  # plain.rs holds no pin: never fetched

    def test_a_binary_source_file_is_screened(self):
        code, out, err, _ = self.run_main('diff --git a/src/lib.rs b/src/lib.rs\nBinary files a/src/lib.rs and b/src/lib.rs differ\n',
                                          {'Cargo.toml': CARGO}, {'src/lib.rs': UNIT})
        self.assertEqual((code, len(out)), (1, 1), err)

    def test_an_unreadable_source_file_is_named(self):
        code, _, err, _ = self.run_main(base.added('src/lib.rs', UNIT), {'Cargo.toml': CARGO}, {'src/lib.rs': base.http_fail()})
        self.assertEqual(code, 2)
        self.assertIn('could not screen src/lib.rs: HTTP 404: Not Found', err)
