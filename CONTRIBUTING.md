# Contributing

## Say how your TV does

This helps most, because only a few models have been tried. Run
`./install-tv.sh TV_ADDRESS check`, or `report` for everything, and add the result to a
[new issue](https://github.com/jubilant-slips/couchclip/issues/new/choose). A TV that
cannot run CouchClip is worth reporting too. Read a report before you post it: issues
are public.

## Change something

For anything bigger than a fix, open an issue first. Keep a pull request to one subject,
and say which TV and webOS version you tried it on, or that you did not.

The tests need Docker and no TV, and take about a minute:

```sh
docker build -t couchclip-hosttest tests
docker run --rm -v "$PWD:/work:ro" -w /work couchclip-hosttest tests/run.sh
for t in app setup report; do
  docker run --rm -v "$PWD:/work:ro" -w /work couchclip-hosttest python3 tests/${t}_test.py
done
```

[Build](docs/reference.md#build) says how to make a package to try on a TV. Pull requests get the
same tests and a package automatically.

- `capture/` is a fork of [hyperion-webos](https://github.com/webosbrew/hyperion-webos).
  A fix that is not about recording is welcome there too.
- `tools/tv-report.sh` runs on TVs with only BusyBox, and its output is posted in public.
  It must not change the TV. Add values by name, never whole files of the TV, and add
  anything private that could be near them to `tests/report_test.py`.
- [docs/findings.md](docs/findings.md) has what was measured on the TV. Add what you find.

Contributions are under the [MIT license](LICENSE).

## Report a security problem

Not in an issue, because those are public. Use
[Report a vulnerability](https://github.com/jubilant-slips/couchclip/security/advisories/new) instead.

## Make a release

Push a tag of three numbers, higher than the last, on `main`:

```sh
git tag 0.3.0 && git push origin 0.3.0
```

GitHub runs the tests, builds the package with that version and publishes it under
Releases. Versions that start with 0 are marked as a pre-release. It also puts the new version in
`repo.json` on the `homebrew` branch, where TVs that added it to Homebrew Channel find the update.
Do not edit that branch: each release replaces it.
