'use strict'
// Local markdown-it 15.2.0 browser bundle. Never load images from chat content.
const markdown=markdownit({html:false,breaks:true,linkify:true}).disable('image')
markdown.validateLink=url=>/^https?:\/\//i.test(url)

function renderMessage(article){
  article.innerHTML=markdown.render(article.textContent)
}
