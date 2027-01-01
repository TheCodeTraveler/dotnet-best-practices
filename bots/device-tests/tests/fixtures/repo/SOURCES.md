# Fixture sources (repo)

The workflow files of `layers/device-tests/` at d0edd1e, frozen, so that a change of the layer doesn't move the line numbers that the
tests name. `test_layer_files.py` reads the layer's files as they are now. The sha256 is of the layer's file.

| Fixture | sha256 of the original | What differs |
|---|---|---|
| `device-tests.yml` | `78c2ec5e53728342ef98d86693f14915e99c69da395e1818455e81f744cd0632` | an older Ubuntu label, more Android entries of a repo's own, and a job that builds the Android app once |
| `shared.env` | `a0b2ab368066de56613a1a8c69f04d964d857bf03e13ce96cb1faf62d466644a` | nothing |
