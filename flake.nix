{
  description = "《不可篡改的边界》的工具链：mdBook 0.5+ 与 Python 3";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      # book.toml 里用了 mdBook 0.4 无法反序列化的键，所以这里必须是不低于 0.5 的 mdbook。
      # 注意：nix 找的是 `devShells.<system>.default`，不是 `devShells.<system>`。
      # 第一版把 mkShell 直接挂在 system 上，本机一直用 /nix/store 里的 mdbook
      # 所以没暴露，CI 第一次 `nix develop` 就报 "does not provide attribute
      # 'devShells.x86_64-linux.default'"。
      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [ mdbook python3 git ];
        };
      });
    };
}
