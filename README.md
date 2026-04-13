cd /path/to/your/project   # e.g. ~/llm_bot
echo "# llm_bot" > README.md
# choose a license, e.g. MIT, or create LICENSE file
git init
git add .gitignore README.md LICENSE
git commit -m "chore: add README, LICENSE and .gitignore"
# add the rest of the project (or selectively)
git add .
git commit -m "chore: initial import of project"