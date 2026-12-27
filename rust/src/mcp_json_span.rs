//! Find value spans in SDK-generated JSON without interpreting its numbers.
//!
//! Serde validates every value and decodes keys. This cursor only finds the
//! delimiters of one object or array at a time; it never handles request data.

use serde::de::IgnoredAny;
use std::{collections::BTreeMap, ops::Range};

pub(crate) type Span = Range<usize>;

struct Cursor<'a> {
    input: &'a [u8],
    start: usize,
    end: usize,
}

impl<'a> Cursor<'a> {
    fn new(input: &'a [u8], span: Span) -> Self {
        Self {
            input,
            start: span.start,
            end: span.end,
        }
    }

    fn space(&mut self) {
        while matches!(
            self.input.get(self.start).filter(|_| self.start < self.end),
            Some(b' ' | b'\t' | b'\r' | b'\n')
        ) {
            self.start += 1;
        }
    }

    fn take(&mut self, byte: u8) -> bool {
        self.space();
        if self.start < self.end && self.input[self.start] == byte {
            self.start += 1;
            true
        } else {
            false
        }
    }

    fn value(&mut self) -> Result<Span, ()> {
        self.space();
        let start = self.start;
        let mut values = serde_json::Deserializer::from_slice(&self.input[start..self.end])
            .into_iter::<IgnoredAny>();
        values.next().ok_or(())?.map_err(|_| ())?;
        self.start += values.byte_offset();
        Ok(start..self.start)
    }

    fn members<T>(
        mut self,
        open: u8,
        close: u8,
        mut member: impl FnMut(&mut Self) -> Result<T, ()>,
    ) -> Result<Vec<T>, ()> {
        if !self.take(open) {
            return Err(());
        }
        let mut found = Vec::new();
        if !self.take(close) {
            loop {
                found.push(member(&mut self)?);
                if self.take(close) {
                    break;
                }
                if !self.take(b',') {
                    return Err(());
                }
            }
        }
        self.space();
        (self.start == self.end).then_some(found).ok_or(())
    }
}

pub(crate) fn object(input: &[u8], span: Span) -> Result<BTreeMap<String, Span>, ()> {
    let pairs = Cursor::new(input, span).members(b'{', b'}', |c| {
        let key = serde_json::from_slice::<String>(&input[c.value()?]).map_err(|_| ())?;
        if !c.take(b':') {
            return Err(());
        }
        Ok((key, c.value()?))
    })?;
    let mut fields = BTreeMap::new();
    for (key, span) in pairs {
        if fields.insert(key, span).is_some() {
            return Err(());
        }
    }
    Ok(fields)
}

pub(crate) fn array(input: &[u8], span: Span) -> Result<Vec<Span>, ()> {
    Cursor::new(input, span).members(b'[', b']', Cursor::value)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spans_keep_nested_tokens_verbatim_and_reject_ambiguous_fields() {
        let input = br#" { "a" : [1e-123, 18446744073709551617, {"x": "{}[]\\\""}], "b": null } "#;
        let fields = object(input, 0..input.len()).unwrap();
        let items = array(input, fields["a"].clone()).unwrap();
        assert_eq!(&input[items[0].clone()], b"1e-123");
        assert_eq!(&input[items[1].clone()], b"18446744073709551617");
        assert_eq!(&input[fields["b"].clone()], b"null");
        for invalid in [
            br#"{"a":0,"\u0061":1}"#.as_slice(),
            br#"{"a":{},}"#,
            br#"{"a":1}{}"#,
        ] {
            assert!(object(invalid, 0..invalid.len()).is_err());
        }
    }
}
