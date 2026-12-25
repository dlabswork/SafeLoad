"""Write office_values.py, the list of fixed words MakeItSafe must not reverse, from the ECMA-376 schemas.

    python scripts/office_values.py <folder> <source note>...

<folder> holds the unpacked .xsd files of OfficeOpenXML-XMLSchema-Strict.zip (ECMA-376 Part 1) and
OfficeOpenXML-XMLSchema-Transitional.zip (Part 4), one sub-folder each. The schemas are not stored in this
repository. Each source note is written into the header of the generated file.
"""
from pathlib import Path
import sys

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scanner import short_namespace  # noqa: E402  (the same key form the scanner looks up)

XS = 'http://www.w3.org/2001/XMLSchema'
BOOLEAN = frozenset({'true', 'false'})
FREE_BUILTINS = {'string', 'normalizedString', 'token', 'NMTOKEN', 'NMTOKENS', 'Name', 'NCName', 'ID', 'IDREF',
                 'IDREFS', 'ENTITY', 'anyURI', 'anySimpleType', 'anyType', 'language', 'QName'}


def tag(name):
    return f'{{{XS}}}{name}'


class Schemas:
    """One set of schema files (strict or transitional) with its named definitions."""

    def __init__(self, folder):
        self.roots = [etree.parse(str(path)).getroot() for path in sorted(folder.glob('*.xsd'))]
        self.named = {}
        for root in self.roots:
            for node in root:
                if isinstance(node.tag, str) and node.get('name'):
                    kind = etree.QName(node).localname
                    self.named[kind, root.get('targetNamespace'), node.get('name')] = node

    def resolve(self, node, reference):
        prefix, _, local = reference.rpartition(':')
        namespace = node.nsmap.get(prefix or None) or node.getroottree().getroot().get('targetNamespace')
        return namespace, local

    def find(self, kind, node, reference):
        return self.named.get((kind, *self.resolve(node, reference)))

    def simple(self, node, reference=None):
        """(words, free): the enumerated words of a simple type, and whether it also allows free text."""
        if reference is not None:
            namespace, local = self.resolve(node, reference)
            if namespace == XS:
                if local == 'boolean':
                    return BOOLEAN, False
                return frozenset(), local in FREE_BUILTINS
            node = self.named.get(('simpleType', namespace, local))
            if node is None:
                return None  # not a simple type
        restriction, union, items = (node.find(tag(n)) for n in ('restriction', 'union', 'list'))
        if restriction is not None:
            words = frozenset(e.get('value') for e in restriction.findall(tag('enumeration')))
            if words:
                return words, False
            words, free = self.simple(restriction, restriction.get('base'))
            return words, free and restriction.find(tag('pattern')) is None
        if union is not None:
            parts = [self.simple(union, name) for name in union.get('memberTypes', '').split()]
            parts += [self.simple(inline) for inline in union.findall(tag('simpleType'))]
            return frozenset().union(*(p[0] for p in parts)), any(p[1] for p in parts)
        if items is not None:  # a space separated list; "*word" marks a word that may appear among others
            if items.get('itemType'):
                words, free = self.simple(items, items.get('itemType'))
            else:
                words, free = self.simple(items.find(tag('simpleType')))
            return frozenset('*' + word for word in words), free
        raise ValueError(f'Unknown simple type: {node.get("name")}')

    def declared(self, node):
        """(words, free) of an attribute or a simple element declaration, or None for a complex element."""
        if node.get('type'):
            return self.simple(node, node.get('type'))
        inline = node.find(tag('simpleType'))
        return None if inline is None else self.simple(inline)

    def complex(self, node):
        """(attributes, text) of a complex type: {(namespace, name): (words, free)} and its text type."""
        attributes, text = {}, None
        for child in node:
            if not isinstance(child.tag, str):
                continue
            kind = etree.QName(child).localname
            if kind == 'attribute':
                if child.get('ref'):
                    namespace, name = self.resolve(child, child.get('ref'))
                    target = self.named.get(('attribute', namespace, name))
                    if target is not None:  # xml:space and the like are declared elsewhere
                        attributes[namespace, name] = self.declared(target) or (frozenset(), True)
                else:
                    schema = child.getroottree().getroot()
                    form = child.get('form', schema.get('attributeFormDefault', 'unqualified'))
                    namespace = schema.get('targetNamespace') if form == 'qualified' else None
                    attributes[namespace, child.get('name')] = self.declared(child) or (frozenset(), True)
            elif kind == 'attributeGroup':
                attributes.update(self.complex(self.find('attributeGroup', child, child.get('ref')))[0])
            elif kind in ('complexContent', 'simpleContent'):
                for step in child:
                    if not isinstance(step.tag, str) or not step.get('base'):
                        continue
                    base = self.find('complexType', step, step.get('base'))
                    if base is not None:
                        inherited, text = self.complex(base)
                        attributes.update(inherited)
                    elif kind == 'simpleContent':
                        text = self.simple(step, step.get('base'))
                    attributes.update(self.complex(step)[0])
        return attributes, text

    def keys(self):
        """Yield (key, words, free) for every element text and attribute that any element declares."""
        for root in self.roots:
            namespace = root.get('targetNamespace')
            owner = short_namespace(namespace)
            if owner is None:
                continue
            for element in root.iter(tag('element')):
                name = element.get('name')
                if not name:
                    continue
                declared = self.declared(element)
                if declared is not None:
                    yield f'{owner} {name}', *declared
                    continue
                if element.get('type'):
                    node = self.find('complexType', element, element.get('type'))
                else:
                    node = element.find(tag('complexType'))
                if node is None:
                    yield f'{owner} {name}', frozenset(), True
                    continue
                attributes, text = self.complex(node)
                if text:
                    yield f'{owner} {name}', *text
                for (space, attribute), (words, free) in attributes.items():
                    if space not in (None, namespace):
                        other = short_namespace(space)
                        if other is None:
                            continue
                        attribute = f'{other}:{attribute}'
                    yield f'{owner} {name} {attribute}', words, free


def collect(folder):
    words, free = {}, set()
    for part in sorted(p for p in folder.iterdir() if p.is_dir()):
        for key, found, open_text in Schemas(part).keys():
            if found:
                words.setdefault(key, set()).update(found)
            if open_text:
                free.add(key)
    return words, free


def render(words, notes):
    groups = {}
    for key, found in words.items():
        groups.setdefault('|'.join(sorted(found)), []).append(key)
    lines = ['"""Generated by scripts/office_values.py. Do not edit by hand.',
             '',
             'Enumerated words of the ECMA-376 (5th edition) Office Open XML schemas, by element and attribute.']
    lines += notes
    lines += ['"""', '', '# (words, keys), both joined by "|". A key is "namespace element" for element text and',
              '# "namespace element attribute" for an attribute. "*word" may appear in a space separated list.',
              'GROUPS = [']
    for found, keys in sorted(groups.items()):
        lines.append('    (' + wrapped(found.split('|'), '|') + ',\n     ' + wrapped(sorted(keys), '|') + '),')
    lines.append(']')
    return '\n'.join(lines) + '\n'


def wrapped(items, separator):
    """A joined string written as literals split over lines of a readable length."""
    lines, line = [], ''
    for item in items:
        if line and len(line) + len(item) > 105:
            lines.append(line)
            line = ''
        line += item + separator
    lines.append(line[:-1])
    return '\n     '.join(map(repr, lines))


def main():
    folder, notes = Path(sys.argv[1]), sys.argv[2:]
    words, free = collect(folder)
    (ROOT / 'office_values.py').write_text(render(words, notes), encoding='utf-8')
    both = sorted(key for key in words if key in free)
    print(f'{len(words)} keys, {len(set().union(*words.values()))} words')
    print(f'{len(both)} keys are also free text somewhere; only their listed words are kept:')
    for key in both:
        print(' ', key, '->', ' '.join(sorted(words[key]))[:80])


if __name__ == '__main__':
    main()
