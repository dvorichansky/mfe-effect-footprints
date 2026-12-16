// Three builds: host (port 8770) and two remotes (8771, 8772) composed with Module Federation.
const path = require('path');
const HtmlWebpackPlugin = require('html-webpack-plugin');
const { ModuleFederationPlugin } = require('webpack').container;

const PORTS = { host: 8770, remote1: 8771, remote2: 8772 };
const common = (name) => ({
  mode: 'production',
  devtool: false,
  context: path.resolve(__dirname, name),
  entry: './index.js',
  output: {
    path: path.resolve(__dirname, 'dist', name),
    publicPath: `http://127.0.0.1:${PORTS[name]}/`,
    uniqueName: name,
    clean: true,
  },
  optimization: { minimize: true },
});

module.exports = [
  {
    ...common('remote1'),
    plugins: [new ModuleFederationPlugin({
      name: 'remote1', filename: 'remoteEntry.js', exposes: { './widget': './widget.js' },
    })],
  },
  {
    ...common('remote2'),
    plugins: [new ModuleFederationPlugin({
      name: 'remote2', filename: 'remoteEntry.js', exposes: { './widget': './widget.js' },
    })],
  },
  {
    ...common('host'),
    plugins: [
      new ModuleFederationPlugin({
        name: 'host',
        remotes: {
          remote1: `remote1@http://127.0.0.1:${PORTS.remote1}/remoteEntry.js`,
          remote2: `remote2@http://127.0.0.1:${PORTS.remote2}/remoteEntry.js`,
        },
      }),
      new HtmlWebpackPlugin({ template: './index.html' }),
    ],
  },
];
