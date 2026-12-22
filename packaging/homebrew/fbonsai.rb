# Put this in your own tap repo: github.com/TheCrappyActionFigureMaster/homebrew-tap/Formula/fbonsai.rb
# then: brew install TheCrappyActionFigureMaster/tap/fbonsai   (works on Linuxbrew too)
class Fbonsai < Formula
  include Language::Python::Virtualenv

  desc "Terminal file explorer that grows your directories as an ASCII bonsai"
  homepage "https://github.com/TheCrappyActionFigureMaster/fbonsai"
  url "https://files.pythonhosted.org/packages/source/f/fbonsai/fbonsai-0.1.0.tar.gz"
  sha256 "REPLACE_WITH_SDIST_SHA256"
  license "MIT"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "./~~~\\.", shell_output("#{bin}/fbonsai --print --color never --width 60 #{testpath}")
  end
end
