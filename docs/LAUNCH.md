# Going online

Do these in order. The details and settings are in [DEPLOYMENT.md](DEPLOYMENT.md).

**You** marks steps only you can do, because they need your accounts or your decision. Claude can do the others, but pushing to `main` and releasing change what the public sees, so they need your go-ahead each time.

## 1. Wake up the database

- [ ] **You:** open the project in [Supabase](https://supabase.com/dashboard). If it is paused, resume it. Free projects pause after about a week without use, and can be resumed for up to a year.
- [ ] **You:** in Vercel, under Project Settings > Environment Variables, check these three for Production:
  - `DATABASE_URL`: the transaction pooler address from Supabase
  - `GLASSPIPE_BASE_URL`: `https://glasspipe.dev`
  - `GLASSPIPE_PINNED_TRACES`: `7sq3QX,TyvF6u`
- [ ] Open the [first](https://glasspipe.dev/t/7sq3QX) and [second](https://glasspipe.dev/t/TyvF6u) sample link. They may work again now.

**Don't press Redeploy in Vercel yet.** The old code breaks when it is built again, because it would get a newer database library it can't use. The new code fixes that, and step 4 puts it online with your new settings.

## 2. Look at it before it is public

- [ ] Finish and merge the open work into `feat/refresh-2026`.
- [ ] Push that branch (not `main`) and open a pull request. This doesn't change the live site.
- [ ] Wait until the tests on the pull request are green.
- [ ] **You:** open the preview link that Vercel adds to the pull request, on your computer and your phone. If the preview uses the same `DATABASE_URL` as the live site, anything you share there ends up in the real database.

## 3. Pick the version

- [ ] **You:** choose the version number. A number can be used only once on PyPI, even if you delete the release.
- [ ] Write it in `packages/sdk/pyproject.toml` and `packages/sdk/src/glasspipe/__init__.py`. In `CHANGELOG.md`, replace "Next version (not released yet)" with the number and date.
- [ ] Run the package check. It builds the package, installs it like a new user would, and publishes nothing:

  ```bash
  packages/sdk/verify_publish.sh
  ```

- [ ] Commit, push the branch, and wait for green tests again.

## 4. Put the website and share service online

- [ ] **You:** merge the pull request into `main`. Vercel puts both online within a few minutes.
- [ ] Run the checks under "Verification" in [DEPLOYMENT.md](DEPLOYMENT.md). `/health` must say `"status": "ok"`.
- [ ] Open both sample links again. If they are gone, share the two sample runs again, put the new ids in `GLASSPIPE_PINNED_TRACES`, and replace the old ids everywhere this finds them:

  ```bash
  git grep -lE "7sq3QX|TyvF6u"
  ```

If something is wrong: **you** can go back to the previous version with Instant Rollback on the project's page in Vercel. After that, new pushes to `main` don't go live until you undo the rollback there.

## 5. Release the package

Do this right after step 4. Until then the website describes features that `pip install glasspipe` doesn't have yet.

- [ ] **You:** on GitHub, open Releases > Draft a new release. Create a tag like `v0.3.0` on `main`, paste in the changelog entry, and press Publish release. **This publishes to PyPI straight away, without asking again.**
- [ ] Take the "next version" notes out of both READMEs (under the introduction) and the website's question about async.
- [ ] Under Actions, wait for "Publish to PyPI". The TestPyPI part may fail. That is fine, as long as `publish-pypi` is green.

## 6. Try it like a stranger

- [ ] In a new folder, follow steps 1 to 3 of the README. `glasspipe --version` must show the new number.
- [ ] Share one run, open the link on your phone, then remove it with the delete token.
- [ ] Look at the [PyPI page](https://pypi.org/project/glasspipe/): the picture shows and the links work.

If the package is broken: **you** can "yank" the release on PyPI, so new installs skip it. Then fix it and release the next number.

## 7. Tell people

- [ ] **You:** record the demo video and post it.
- [ ] Watch for emails from Supabase. It warns you about a week before it pauses a database that is hardly used, and shared links stop working once it does. A free uptime checker that opens `https://glasspipe.dev/health` every hour should keep it awake, because that page reads the database, and tells you when the site is down.
