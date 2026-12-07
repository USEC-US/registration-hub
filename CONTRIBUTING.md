# Contributing

Thanks for helping out! Whether you're a USEC staff member or someone who just found us on GitHub, contributions are welcome: bug reports, ideas, docs, and code.

## Reporting bugs and ideas

- Use the [Issues tab](https://github.com/USEC-US/registration-hub/issues) for bugs, feedback and feature ideas.
- **Security problems:** please don't open a public issue. Email [hcmusec@gmail.com](mailto:hcmusec@gmail.com) instead.
- Planning something big? Open an issue first so we can agree on the direction before you spend hours on it.

## Getting set up

Follow the [README](README.md): install [mise](https://mise.jdx.dev/), run `mise install && mise run install`, copy the `.env.example` files, then `mise run dev`.

Before pushing, run the same checks CI does:

```sh
mise run lint
mise run format
mise run check
mise run test
mise run server:migrations:check   # if you touched Django models
```

## Making a change

1. **Staff** can branch straight from `main`. **Everyone else**, fork the repo and branch from your fork.
2. Name the branch `<type>/<short-name>`, e.g. `feat/admin-branding` or `fix/swiss-pairing`.
3. Keep the change focused. One PR, one purpose. Small PRs get reviewed faster.
4. Open a PR against `main` and fill in the template.
5. CI (`server` and `web`) must be green, every commit must be signed, and one person needs to approve. Then merge it.

`main` doesn't accept direct pushes, so everything goes through a PR.

### Signing your commits

`main` only takes *Verified* commits. Set up SSH signing once:

```sh
git config --global gpg.format ssh
git config --global user.signingkey ~/.ssh/id_ed25519.pub
git config --global commit.gpgsign true
```

Then add the **same public key a second time** on GitHub as a **Signing Key** (Settings → SSH and GPG keys → New SSH key → Key type: *Signing Key*). A key added only for authentication doesn't make commits Verified. Check with `git log --show-signature -1`, and look for the *Verified* badge on your PR. Stuck on setup? Just ask, we'll help.

Already pushed unsigned commits? Re-sign them and update your branch:

```sh
git rebase --exec 'git commit --amend --no-edit -S' main
git push --force-with-lease
```

### Commit messages

We loosely follow [Conventional Commits](https://www.conventionalcommits.org/), e.g. `feat(registrations): add review panel` or `fix(competitions): keep byes out of standings`. Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`. It's a habit, not a gate. Nobody will block your PR over it.

## Using AI tools

AI tools are welcome here, and a lot of this project was built with them. We just ask that you stay the author of what you submit, because the person who commits the code is the one answerable for it.

**You own it.**
- Read your whole diff before opening the PR. Don't submit raw agent output you haven't reviewed.
- You should be able to explain every line and every choice (libraries, data structures, trade-offs). "The AI wrote it" isn't an answer, and a PR whose author can't explain it will be sent back, however good it looks.
- The PR template's **Why this design** section is where you do that: what you chose, what you rejected, and why.
- If AI wrote a large chunk, say so in the PR. It's not frowned upon; it just tells reviewers where to look harder.

**Prove it works.**
- Run the checks above yourself, and show the result in the PR. A passing CI run isn't a substitute for having tried it.
- Behaviour changes come with tests. Confirm a new test actually fails without your change, since AI-written tests love to pass vacuously.

**Keep it secure.**
- Never paste secrets, `.env` contents, database dumps, or real player data (names, contacts, payment proofs, bank details) into an external AI tool. Don't give an AI agent production credentials.
- Never commit keys or tokens, even "temporary" ones.
- Verify any new dependency: that it exists, is the package you think it is, and is maintained. AI tools sometimes invent or misspell package names. Say why it's needed in the PR; if it's easy to do without, do without.
- Treat generated code touching auth, payments, permissions, uploads or user input as high-risk, and review it more slowly.

**Respect the licence.** Contributions are released under [AGPL-3.0](LICENSE). Don't submit code you don't have the right to, including AI output that reproduces someone else's code.

Reviewers may ask "why this and not that?" about any line. Large PRs that look unreviewed may be closed with a request to split them up and resubmit. That's about keeping quality high, not about AI.

## Questions?

Ask in the issue or PR, or ask a staff member. No question is too basic.
