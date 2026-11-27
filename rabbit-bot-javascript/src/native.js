'use strict';

const { RabbitError } = require('./contracts');

let instance;
function getFFI() {
  if (instance) return instance;
  try {
    instance = require('node:ffi');
  } catch (error) {
    throw new RabbitError('unsupported', `This Node.js build must provide node:ffi: ${error.message}`);
  }
  if (typeof instance.DynamicLibrary !== 'function' || typeof instance.toBuffer !== 'function') {
    throw new RabbitError('unsupported', 'This Node.js build has an incompatible node:ffi API');
  }
  return instance;
}

function bind(library, name, result, arguments_) {
  return library.getFunction(name, { return: result, arguments: arguments_ });
}

function utf16(value) { return Buffer.from(`${value}\0`, 'utf16le'); }

module.exports = { getFFI, bind, utf16 };