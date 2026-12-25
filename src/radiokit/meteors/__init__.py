"""Detect meteors by radio (forward scatter).

A meteor's trail reflects a distant transmitter for a moment, usually one below the horizon. This
package finds these echoes in a narrow band around the transmitter's carrier. It has nothing to do
with the Meteor-M weather satellites, which are in :mod:`radiokit.server.meteor`.

One receiver can count echoes. It can't tell where a meteor was, where it came from, how bright it
was, or which shower it belongs to.
"""
