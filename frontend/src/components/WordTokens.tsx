import { Fragment, memo } from 'react'

const WORD_TOKEN_RE = /([A-Za-z]+(?:[-'’][A-Za-z]+)*)/g

function WordTokensBase({ text }: { text: string }) {
  if (!text) return null
  const parts = text.split(WORD_TOKEN_RE)
  return (
    <>
      {parts.map((part, i) => {
        if (!part) return null
        if (i % 2 === 1) {
          return <span key={i} className="w-tok" data-word={part}>{part}</span>
        }
        return <Fragment key={i}>{part}</Fragment>
      })}
    </>
  )
}

export const WordTokens = memo(WordTokensBase)
export default WordTokens
