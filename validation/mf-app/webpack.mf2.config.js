// Same app built with Module Federation 2.0 (@module-federation/enhanced): remotes via mf-manifest.json.
const path = require('path');
const HtmlWebpackPlugin = require('html-webpack-plugin');
const { ModuleFederationPlugin } = require('@module-federation/enhanced/webpack');

const PORTS = { host: 8780, remote1: 8781, remote2: 8782 };
const common = (name) => ({
  mode: 'production', devtool: false,
  context: path.resolve(__dirname, name),
  entry: './index.js',
  output: { path: path.resolve(__dirname, 'dist-mf2', name), publicPath: `http://127.0.0.1:${PORTS[name]}/`, uniqueName: name + '_mf2', clean: true },
});
const remote = (name) => ({
  ...common(name),
  plugins: [new ModuleFederationPlugin({ name, filename: 'remoteEntry.js', exposes: { './widget': './widget.js' }, dts: false })],
});
module.exports = [
  remote('remote1'),
  remote('remote2'),
  {
    ...common('host'),
    plugins: [
      new ModuleFederationPlugin({
        name: 'host', dts: false,
        remotes: {
          remote1: `remote1@http://127.0.0.1:${PORTS.remote1}/mf-manifest.json`,
          remote2: `remote2@http://127.0.0.1:${PORTS.remote2}/mf-manifest.json`,
        },
      }),
      new HtmlWebpackPlugin({ template: './index.html' }),
    ],
  },
];
