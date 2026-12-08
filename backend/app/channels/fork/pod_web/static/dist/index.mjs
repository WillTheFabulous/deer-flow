var Ae,w,tt,qt,X,Xe,nt,ot,De,we,ge,rt,Ne,Re,Je,it,Se={},Pe=[],zt=/acit|ex(?:s|g|n|p|$)|rph|grid|ows|mnc|ntw|ine[ch]|zoo|^ord|itera/i,Fe=Array.isArray;function K(e,t){for(var n in t)e[n]=t[n];return e}function He(e){e&&e.parentNode&&e.parentNode.removeChild(e)}function Bt(e,t,n){var o,i,r,l={};for(r in t)r=="key"?o=t[r]:r=="ref"?i=t[r]:l[r]=t[r];if(arguments.length>2&&(l.children=arguments.length>3?Ae.call(arguments,2):n),typeof e=="function"&&e.defaultProps!=null)for(r in e.defaultProps)l[r]===void 0&&(l[r]=e.defaultProps[r]);return Ce(e,l,o,i,null)}function Ce(e,t,n,o,i){var r={type:e,props:t,key:n,ref:o,__k:null,__:null,__b:0,__e:null,__c:null,constructor:void 0,__v:i??++tt,__i:-1,__u:0};return i==null&&w.vnode!=null&&w.vnode(r),r}function ce(e){return e.children}function Te(e,t){this.props=e,this.context=t}function re(e,t){if(t==null)return e.__?re(e.__,e.__i+1):null;for(var n;t<e.__k.length;t++)if((n=e.__k[t])!=null&&n.__e!=null)return n.__e;return typeof e.type=="function"?re(e):null}function Vt(e){if(e.__P&&e.__d){var t=e.__v,n=t.__e,o=[],i=[],r=K({},t);r.__v=t.__v+1,w.vnode&&w.vnode(r),Ue(e.__P,r,t,e.__n,e.__P.namespaceURI,32&t.__u?[n]:null,o,n??re(t),!!(32&t.__u),i),r.__v=t.__v,r.__.__k[r.__i]=r,ct(o,r,i),t.__e=t.__=null,r.__e!=n&&st(r)}}function st(e){if((e=e.__)!=null&&e.__c!=null)return e.__e=e.__c.base=null,e.__k.some(function(t){if(t!=null&&t.__e!=null)return e.__e=e.__c.base=t.__e}),st(e)}function Le(e){(!e.__d&&(e.__d=!0)&&X.push(e)&&!Ie.__r++||Xe!=w.debounceRendering)&&((Xe=w.debounceRendering)||nt)(Ie)}function Ie(){try{for(var e,t=1;X.length;)X.length>t&&X.sort(ot),e=X.shift(),t=X.length,Vt(e)}finally{X.length=Ie.__r=0}}function at(e,t,n,o,i,r,l,d,p,c,f){var b,a,u,v,x,k,C=o&&o.__k||Pe,m=t.length;for(p=Wt(n,t,C,p,m),b=0;b<m;b++)(u=n.__k[b])!=null&&(a=u.__i!=-1&&C[u.__i]||Se,u.__i=b,k=Ue(e,u,a,i,r,l,d,p,c,f),v=u.__e,u.ref&&a.ref!=u.ref&&(a.ref&&qe(a.ref,null,u),f.push(u.ref,u.__c||v,u)),x==null&&v!=null&&(x=v),4&u.__u?(p=lt(u,p,e),a.__e&&(a.__e=null)):typeof u.type=="function"&&k!==void 0?p=k:v&&(p=v.nextSibling),u.__u&=-7);return n.__e=x,p}function Wt(e,t,n,o,i){var r,l,d,p,c,f=n.length,b=f,a=0;for(e.__k=new Array(i),r=0;r<i;r++)(l=t[r])!=null&&typeof l!="boolean"&&typeof l!="function"?(typeof l=="string"||typeof l=="number"||typeof l=="bigint"||l.constructor==String?l=e.__k[r]=Ce(null,l,null,null,null):Fe(l)?l=e.__k[r]=Ce(ce,{children:l},null,null,null):l.constructor===void 0&&l.__b>0?l=e.__k[r]=Ce(l.type,l.props,l.key,l.ref?l.ref:null,l.__v):e.__k[r]=l,p=r+a,l.__=e,l.__b=e.__b+1,d=null,(c=l.__i=Kt(l,n,p,b))!=-1&&(b--,(d=n[c])&&(d.__u|=2)),d==null||d.__v==null?(c==-1&&(i>f?a--:i<f&&a++),typeof l.type!="function"&&(l.__u|=4)):c!=p&&(c==p-1?a--:c==p+1?a++:(c>p?a--:a++,l.__u|=4))):e.__k[r]=null;if(b)for(r=0;r<f;r++)(d=n[r])!=null&&(2&d.__u)==0&&(d.__e==o&&(o=re(d)),ut(d,d));return o}function lt(e,t,n){var o,i;if(typeof e.type=="function"){for(o=e.__k,i=0;o&&i<o.length;i++)o[i]&&(o[i].__=e,t=lt(o[i],t,n));return t}e.__e!=t&&(t&&e.type&&!t.parentNode&&(t=re(e)),t=n.insertBefore(e.__e,t||null));do t=t&&t.nextSibling;while(t!=null&&t.nodeType==8);return t}function Kt(e,t,n,o){var i,r,l,d=e.key,p=e.type,c=t[n],f=c!=null&&(2&c.__u)==0;if(c===null&&d==null||f&&d==c.key&&p==c.type)return n;if(o>(f?1:0)){for(i=n-1,r=n+1;i>=0||r<t.length;)if((c=t[l=i>=0?i--:r++])!=null&&(2&c.__u)==0&&d==c.key&&p==c.type)return l}return-1}function Ye(e,t,n){t[0]=="-"?e.setProperty(t,n??""):e[t]=n==null?"":typeof n!="number"||zt.test(t)?n:n+"px"}function ke(e,t,n,o,i){var r,l;e:if(t=="style")if(typeof n=="string")e.style.cssText=n;else{if(typeof o=="string"&&(e.style.cssText=o=""),o)for(t in o)n&&t in n||Ye(e.style,t,"");if(n)for(t in n)o&&n[t]==o[t]||Ye(e.style,t,n[t])}else if(t[0]=="o"&&t[1]=="n")r=t!=(t=t.replace(rt,"$1")),l=t.toLowerCase(),t=l in e||t=="onFocusOut"||t=="onFocusIn"?l.slice(2):t.slice(2),e.l||(e.l={}),e.l[t+r]=n,n?o?n[ge]=o[ge]:(n[ge]=Ne,e.addEventListener(t,r?Je:Re,r)):e.removeEventListener(t,r?Je:Re,r);else{if(i=="http://www.w3.org/2000/svg")t=t.replace(/xlink(H|:h)/,"h").replace(/sName$/,"s");else if(t!="width"&&t!="height"&&t!="href"&&t!="list"&&t!="form"&&t!="tabIndex"&&t!="download"&&t!="rowSpan"&&t!="colSpan"&&t!="role"&&t!="popover"&&t in e)try{e[t]=n??"";break e}catch{}typeof n=="function"||(n==null||n===!1&&t[4]!="-"?e.removeAttribute(t):e.setAttribute(t,t=="popover"&&n==1?"":n))}}function et(e){return function(t){if(this.l){var n=this.l[t.type+e];if(t[we]==null)t[we]=Ne++;else if(t[we]<n[ge])return;return n(w.event?w.event(t):t)}}}function Ue(e,t,n,o,i,r,l,d,p,c){var f,b,a,u,v,x,k,C,m,h,S,P,N,ne,J,Z,F=t.type;if(t.constructor!==void 0)return null;128&n.__u&&(p=!!(32&n.__u),r=[d=t.__e=n.__e]),(f=w.__b)&&f(t);e:if(typeof F=="function"){b=l.length;try{if(m=t.props,h=F.prototype&&F.prototype.render,S=(f=F.contextType)&&o[f.__c],P=f?S?S.props.value:f.__:o,n.__c?C=(a=t.__c=n.__c).__=a.__E:(h?t.__c=a=new F(m,P):(t.__c=a=new Te(m,P),a.constructor=F,a.render=Qt),S&&S.sub(a),a.state||(a.state={}),a.__n=o,u=a.__d=!0,a.__h=[],a._sb=[]),h&&a.__s==null&&(a.__s=a.state),h&&F.getDerivedStateFromProps!=null&&(a.__s==a.state&&(a.__s=K({},a.__s)),K(a.__s,F.getDerivedStateFromProps(m,a.__s))),v=a.props,x=a.state,a.__v=t,u)h&&F.getDerivedStateFromProps==null&&a.componentWillMount!=null&&a.componentWillMount(),h&&a.componentDidMount!=null&&a.__h.push(a.componentDidMount);else{if(h&&F.getDerivedStateFromProps==null&&m!==v&&a.componentWillReceiveProps!=null&&a.componentWillReceiveProps(m,P),t.__v==n.__v||!a.__e&&a.shouldComponentUpdate!=null&&a.shouldComponentUpdate(m,a.__s,P)===!1){t.__v!=n.__v&&(a.props=m,a.state=a.__s,a.__d=!1),t.__e=n.__e,t.__k=n.__k,t.__k.some(function(z){z&&(z.__=t)}),Pe.push.apply(a.__h,a._sb),a._sb=[],a.__h.length&&l.push(a),d=re(n);break e}a.componentWillUpdate!=null&&a.componentWillUpdate(m,a.__s,P),h&&a.componentDidUpdate!=null&&a.__h.push(function(){a.componentDidUpdate(v,x,k)})}if(a.context=P,a.props=m,a.__P=e,a.__e=!1,N=w.__r,ne=0,h)a.state=a.__s,a.__d=!1,N&&N(t),f=a.render(a.props,a.state,a.context),Pe.push.apply(a.__h,a._sb),a._sb=[];else do a.__d=!1,N&&N(t),f=a.render(a.props,a.state,a.context),a.state=a.__s;while(a.__d&&++ne<25);a.state=a.__s,a.getChildContext!=null&&(o=K(K({},o),a.getChildContext())),h&&!u&&a.getSnapshotBeforeUpdate!=null&&(k=a.getSnapshotBeforeUpdate(v,x)),J=f!=null&&f.type===ce&&f.key==null?pt(f.props.children):f,d=at(e,Fe(J)?J:[J],t,n,o,i,r,l,d,p,c),a.base=t.__e,t.__u&=-161,a.__h.length&&l.push(a),C&&(a.__E=a.__=null)}catch(z){if(l.length=b,t.__v=null,p||r!=null){if(z.then){for(t.__u|=p?160:128;d&&d.nodeType==8&&d.nextSibling;)d=d.nextSibling;r!=null&&(r[r.indexOf(d)]=null),t.__e=d}else if(r!=null)for(Z=r.length;Z--;)He(r[Z])}else t.__e=n.__e;t.__k==null&&(t.__k=n.__k||[]),z.then||dt(t),w.__e(z,t,n)}}else r==null&&t.__v==n.__v?(t.__k=n.__k,t.__e=n.__e):d=t.__e=Gt(n.__e,t,n,o,i,r,l,p,c);return(f=w.diffed)&&f(t),128&t.__u?void 0:d}function dt(e){e&&(e.__c&&(e.__c.__e=!0),e.__k&&e.__k.some(dt))}function ct(e,t,n){for(var o=0;o<n.length;o++)qe(n[o],n[++o],n[++o]);w.__c&&w.__c(t,e),e.some(function(i){try{e=i.__h,i.__h=[],e.some(function(r){r.call(i)})}catch(r){w.__e(r,i.__v)}})}function pt(e){return typeof e!="object"||e==null||e.__b>0?e:Fe(e)?e.map(pt):e.constructor!==void 0?null:K({},e)}function Gt(e,t,n,o,i,r,l,d,p){var c,f,b,a,u,v,x,k=n.props||Se,C=t.props,m=t.type;if(m=="svg"?i="http://www.w3.org/2000/svg":m=="math"?i="http://www.w3.org/1998/Math/MathML":i||(i="http://www.w3.org/1999/xhtml"),r!=null){for(c=0;c<r.length;c++)if((u=r[c])&&"setAttribute"in u==!!m&&(m?u.localName==m:u.nodeType==3)){e=u,r[c]=null;break}}if(e==null){if(m==null)return document.createTextNode(C);e=document.createElementNS(i,m,C.is&&C),d&&(w.__m&&w.__m(t,r),d=!1),r=null}if(m==null)k===C||d&&e.data==C||(e.data=C);else{if(r=m=="textarea"&&C.defaultValue!=null?null:r&&Ae.call(e.childNodes),!d&&r!=null)for(k={},c=0;c<e.attributes.length;c++)k[(u=e.attributes[c]).name]=u.value;for(c in k)u=k[c],c=="dangerouslySetInnerHTML"?b=u:c=="children"||c in C||c=="value"&&"defaultValue"in C||c=="checked"&&"defaultChecked"in C||ke(e,c,null,u,i);for(c in C)u=C[c],c=="children"?a=u:c=="dangerouslySetInnerHTML"?f=u:c=="value"?v=u:c=="checked"?x=u:d&&typeof u!="function"||k[c]===u||ke(e,c,u,k[c],i);if(f)d||b&&(f.__html==b.__html||f.__html==e.innerHTML)||(e.innerHTML=f.__html),t.__k=[];else if(b&&(e.innerHTML=""),at(t.type=="template"?e.content:e,Fe(a)?a:[a],t,n,o,m=="foreignObject"?"http://www.w3.org/1999/xhtml":i,r,l,r?r[0]:n.__k&&re(n,0),d,p),r!=null)for(c=r.length;c--;)He(r[c]);d&&m!="textarea"||(c="value",m=="progress"&&v==null?e.removeAttribute("value"):v!=null&&(v!==e[c]||m=="progress"&&!v||m=="option"&&v!=k[c])&&ke(e,c,v,k[c],i),c="checked",x!=null&&x!=e[c]&&ke(e,c,x,k[c],i))}return e}function qe(e,t,n){try{if(typeof e=="function"){var o=typeof e.__u=="function";o&&e.__u(),o&&t==null||(e.__u=e(t))}else e.current=t}catch(i){w.__e(i,n)}}function ut(e,t,n){var o,i;if(w.unmount&&w.unmount(e),(o=e.ref)&&(o.current&&o.current!=e.__e||qe(o,null,t)),(o=e.__c)!=null){if(o.componentWillUnmount)try{o.componentWillUnmount()}catch(r){w.__e(r,t)}o.base=o.__P=o.__n=null}if(o=e.__k)for(i=0;i<o.length;i++)o[i]&&ut(o[i],t,n||typeof e.type!="function");n||He(e.__e),e.__c=e.__=e.__e=void 0}function Qt(e,t,n){return this.constructor(e,n)}function ze(e,t,n){var o,i,r,l;t==document&&(t=document.documentElement),w.__&&w.__(e,t),i=(o=typeof n=="function")?null:n&&n.__k||t.__k,r=[],l=[],Ue(t,e=(!o&&n||t).__k=Bt(ce,null,[e]),i||Se,Se,t.namespaceURI,!o&&n?[n]:i?null:t.firstChild?Ae.call(t.childNodes):null,r,!o&&n?n:i?i.__e:t.firstChild,o,l),ct(r,e,l),e.props.children=null}function Be(e){function t(n){var o,i;return this.getChildContext||(o=new Set,(i={})[t.__c]=this,this.getChildContext=function(){return i},this.componentWillUnmount=function(){o=null},this.shouldComponentUpdate=function(r){this.props.value!=r.value&&o.forEach(function(l){l.__e=!0,Le(l)})},this.sub=function(r){o.add(r);var l=r.componentWillUnmount;r.componentWillUnmount=function(){o&&o.delete(r),l&&l.call(r)}}),n.children}return t.__c="__cC"+it++,t.__=e,t.Provider=t.__l=(t.Consumer=function(n,o){return n.children(o)}).contextType=t,t}Ae=Pe.slice,w={__e:function(e,t,n,o){for(var i,r,l;t=t.__;)if((i=t.__c)&&!i.__)try{if((r=i.constructor)&&r.getDerivedStateFromError!=null&&(i.setState(r.getDerivedStateFromError(e)),l=i.__d),i.componentDidCatch!=null&&(i.componentDidCatch(e,o||{}),l=i.__d),l)return i.__E=i}catch(d){e=d}throw e}},tt=0,qt=function(e){return e!=null&&e.constructor===void 0},Te.prototype.setState=function(e,t){var n;n=this.__s!=null&&this.__s!=this.state?this.__s:this.__s=K({},this.state),typeof e=="function"&&(e=e(K({},n),this.props)),e&&K(n,e),e!=null&&this.__v&&(t&&this._sb.push(t),Le(this))},Te.prototype.forceUpdate=function(e){this.__v&&(this.__e=!0,e&&this.__h.push(e),Le(this))},Te.prototype.render=ce,X=[],nt=typeof Promise=="function"?Promise.prototype.then.bind(Promise.resolve()):setTimeout,ot=function(e,t){return e.__v.__b-t.__v.__b},Ie.__r=0,De=Math.random().toString(8),we="__d"+De,ge="__a"+De,rt=/(PointerCapture)$|Capture$/i,Ne=0,Re=et(!1),Je=et(!0),it=0;var pe,I,Ve,ft,he=0,xt=[],$=w,_t=$.__b,mt=$.__r,gt=$.diffed,ht=$.__c,bt=$.unmount,vt=$.__;function Ee(e,t){$.__h&&$.__h(I,e,he||t),he=0;var n=I.__H||(I.__H={__:[],__h:[]});return e>=n.__.length&&n.__.push({}),n.__[e]}function y(e){return he=1,Zt(wt,e)}function Zt(e,t,n){var o=Ee(pe++,2);if(o.t=e,!o.__c&&(o.__=[n?n(t):wt(void 0,t),function(d){var p=o.__N?o.__N[0]:o.__[0],c=o.t(p,d);p!==c&&(o.__N=[c,o.__[1]],o.__c.setState({}))}],o.__c=I,!I.__f)){var i=function(d,p,c){if(!o.__c.__H)return!0;var f=!1,b=o.__c.props!==d;if(o.__c.__H.__.some(function(u){if(u.__N){f=!0;var v=u.__[0];u.__=u.__N,u.__N=void 0,v!==u.__[0]&&(b=!0)}}),r){var a=r.call(this,d,p,c);return f?a||b:a}return!f||b};I.__f=!0;var r=I.shouldComponentUpdate,l=I.componentWillUpdate;I.componentWillUpdate=function(d,p,c){if(this.__e){var f=r;r=void 0,i(d,p,c),r=f}l&&l.call(this,d,p,c)},I.shouldComponentUpdate=i}return o.__N||o.__}function G(e,t){var n=Ee(pe++,3);!$.__s&&kt(n.__H,t)&&(n.__=e,n.u=t,I.__H.__h.push(n))}function B(e){return he=5,ie(function(){return{current:e}},[])}function ie(e,t){var n=Ee(pe++,7);return kt(n.__H,t)&&(n.__=e(),n.__H=t,n.__h=e),n.__}function H(e,t){return he=8,ie(function(){return e},t)}function be(e){var t=I.context[e.__c],n=Ee(pe++,9);return n.c=e,t?(n.__==null&&(n.__=!0,t.sub(I)),t.props.value):e.__}function Xt(){for(var e;e=xt.shift();){var t=e.__H;if(e.__P&&t)try{t.__h.some(Oe),t.__h.some(We),t.__h=[]}catch(n){t.__h=[],$.__e(n,e.__v)}}}$.__b=function(e){I=null,_t&&_t(e)},$.__=function(e,t){e&&t.__k&&t.__k.__m&&(e.__m=t.__k.__m),vt&&vt(e,t)},$.__r=function(e){mt&&mt(e),pe=0;var t=(I=e.__c).__H;t&&(Ve===I?(t.__h=[],I.__h=[],t.__.some(function(n){n.__N&&(n.__=n.__N),n.u=n.__N=void 0})):(t.__h.some(Oe),t.__h.some(We),t.__h=[],pe=0)),Ve=I},$.diffed=function(e){gt&&gt(e);var t=e.__c;t&&t.__H&&(t.__H.__h.length&&(xt.push(t)!==1&&ft===$.requestAnimationFrame||((ft=$.requestAnimationFrame)||Yt)(Xt)),t.__H.__.some(function(n){n.u&&(n.__H=n.u,n.u=void 0)})),Ve=I=null},$.__c=function(e,t){t.some(function(n){try{n.__h.some(Oe),n.__h=n.__h.filter(function(o){return!o.__||We(o)})}catch(o){t.some(function(i){i.__h&&(i.__h=[])}),t=[],$.__e(o,n.__v)}}),ht&&ht(e,t)},$.unmount=function(e){bt&&bt(e);var t,n=e.__c;n&&n.__H&&(n.__H.__.some(function(o){try{Oe(o)}catch(i){t=i}}),n.__H=void 0,t&&$.__e(t,n.__v))};var yt=typeof requestAnimationFrame=="function";function Yt(e){var t,n=function(){clearTimeout(o),yt&&cancelAnimationFrame(t),setTimeout(e)},o=setTimeout(n,35);yt&&(t=requestAnimationFrame(n))}function Oe(e){var t=I,n=e.__c;typeof n=="function"&&(e.__c=void 0,n()),I=t}function We(e){var t=I;e.__c=e.__(),I=t}function kt(e,t){return!e||e.length!==t.length||t.some(function(n,o){return n!==e[o]})}function wt(e,t){return typeof t=="function"?t(e):t}var ve="/api/fork/pod",Ct="/api/langgraph/fork/pod",Tt="web:",Ke=class extends Error{status;constructor(t,n){super(n),this.status=t}};function en(){for(let e of document.cookie.split("; "))if(e.startsWith("csrf_token="))return decodeURIComponent(e.slice(11));return null}function tn(e,t){if(e!==null&&typeof e=="object"&&"detail"in e){let n=e.detail;if(typeof n=="string"&&n)return n}return t===413?"文件太大了":`请求没成功（${t}）`}async function Y(e,t={},n=ve){let o=new Headers(t.headers);o.set("Accept","application/json");let i=(t.method??"GET").toUpperCase();if(i!=="GET"&&i!=="HEAD"){let p=en();p&&o.set("X-CSRF-Token",p)}let r=await fetch(`${n}${e}`,{...t,headers:o,credentials:"include"}),l=await r.text(),d=null;if(l)try{d=JSON.parse(l)}catch{d=null}if(!r.ok)throw new Ke(r.status,r.status===401?"登录过期了：刷新页面重新登录":tn(d,r.status));return d}function St(e,t){return{method:"POST",body:JSON.stringify(e),headers:{"Content-Type":"application/json"},signal:t??null}}var R={me:e=>Y("/me",{signal:e??null}),feed:(e,t)=>{let n=new URLSearchParams({scope:e.scope});return e.before!==void 0&&n.set("before",String(e.before)),e.after!==void 0&&n.set("after",String(e.after)),e.kind&&n.set("kind",e.kind),e.q&&n.set("q",e.q),Y(`/feed?${n.toString()}`,{signal:t??null})},kinds:(e,t)=>Y(`/feed/kinds?scope=${e}`,{signal:t??null}),dashboard:e=>Y("/card/dashboard",{signal:e??null}),action:(e,t,n)=>Y("/card/action",St({value:e,form_value:t},n)),quick:(e,t)=>Y("/quick",St({text:e},t)),intake:(e,t,n,o)=>{let i=new FormData;return i.append("files",e),i.append("position",String(t)),i.append("total",String(n)),Y("/intake",{method:"POST",body:i,signal:o??null},Ct)},customPhoto:(e,t,n)=>{let o=new FormData;return o.append("text",e),o.append("photo",t),Y("/custom-photo",{method:"POST",body:o,signal:n??null},Ct)}};function Pt(e){return e.startsWith(Tt)?`${ve}/files/${encodeURIComponent(e.slice(Tt.length))}`:`${ve}/assets/image/${encodeURIComponent(e)}`}function It(e){return`${ve}/assets/file/${encodeURIComponent(e)}`}function ye(e){let t=e.trim();return/^https?:\/\/[^\s]+$/i.test(t)||t.startsWith(`${ve}/`)&&!t.includes("..")?t:null}function V(e){return e!==null&&typeof e=="object"&&!Array.isArray(e)?e:null}function W(e){return Array.isArray(e)?e:[]}function j(e){return typeof e=="string"?e:null}function $e(e){return typeof e=="number"&&Number.isFinite(e)?e:null}function se(e){let t=V(e);return j(t?.content)??j(e)??""}var nn=new Set(["red","green","blue","grey","gray","orange","yellow","purple","carmine","violet","indigo","wathet","turquoise"]),on=/\[([^\]\n]+)\]\(([^)\s]+)\)|\*\*([^*\n]+?)\*\*|~~([^~\n]+?)~~|`([^`\n]+)`|<font\s+color=['"]?([A-Za-z-]+)['"]?\s*>(.*?)<\/font>|<at\s+(?:id|user_id|open_id)=['"]?([\w-]+)['"]?\s*>\s*<\/at>|(https?:\/\/[^\s<>()（）\]]+)/g;function ae(e){let t=[],n=new RegExp(on.source,"g"),o=0,i;for(;(i=n.exec(e))!==null;){i.index>o&&t.push({kind:"text",text:e.slice(o,i.index)});let[r,l,d,p,c,f,b,a,u,v]=i;if(l!==void 0&&d!==void 0)t.push({kind:"link",href:ye(d),children:ae(l)});else if(p!==void 0)t.push({kind:"bold",children:ae(p)});else if(c!==void 0)t.push({kind:"strike",children:ae(c)});else if(f!==void 0)t.push({kind:"code",text:f});else if(b!==void 0&&a!==void 0){let x=b.toLowerCase();t.push({kind:"color",color:nn.has(x)?x==="gray"?"grey":x:null,children:ae(a)})}else u!==void 0?t.push({kind:"mention",text:u==="all"?"@所有人":"@成员"}):v!==void 0?t.push({kind:"link",href:ye(v),children:[{kind:"text",text:v}]}):t.push({kind:"text",text:r});o=i.index+r.length}return o<e.length&&t.push({kind:"text",text:e.slice(o)}),t}function At(e){let t=[];for(let o of e.replace(/\r\n?/g,`
`).split(`
`)){if(!o.trim()){t.push({kind:"blank"});continue}let i=/^\s*[-•·]\s+(.*)$/.exec(o);if(i){t.push({kind:"bullet",inline:ae(i[1]??"")});continue}let r=/^\s*(\d{1,3})(?:[.)]\s+|、\s*)(.*)$/.exec(o);if(r&&r[2]){t.push({kind:"ordered",marker:`${r[1]??""}.`,inline:ae(r[2])});continue}t.push({kind:"line",inline:ae(o)})}let n=t.filter((o,i)=>o.kind!=="blank"||i>0&&t[i-1]?.kind!=="blank");for(;n[0]?.kind==="blank";)n.shift();for(;n[n.length-1]?.kind==="blank";)n.pop();return n}var rn=0;function s(e,t,n,o,i,r){t||(t={});var l,d,p=t;if("ref"in p)for(d in p={},t)d=="ref"?l=t[d]:p[d]=t[d];var c={type:e,props:p,key:n,ref:l,__k:null,__:null,__b:0,__e:null,__c:null,constructor:void 0,__v:--rn,__i:-1,__u:0,__source:i,__self:r};if(typeof e=="function"&&(l=e.defaultProps))for(d in l)p[d]===void 0&&(p[d]=l[d]);return w.vnode&&w.vnode(c),c}function ee(e){return e.map((t,n)=>{switch(t.kind){case"text":return t.text;case"bold":return s("strong",{children:ee(t.children)},n);case"strike":return s("s",{children:ee(t.children)},n);case"code":return s("code",{children:t.text},n);case"mention":return s("span",{class:"md-mention",children:t.text},n);case"color":return s("span",{class:t.color?`md-color md-color-${t.color}`:void 0,children:ee(t.children)},n);case"link":return t.href?s("a",{href:t.href,target:"_blank",rel:"noopener noreferrer",children:ee(t.children)},n):s("span",{children:ee(t.children)},n)}})}function sn(e,t){switch(e.kind){case"blank":return s("div",{class:"md-gap"},t);case"bullet":return s("div",{class:"md-line md-bullet",children:ee(e.inline)},t);case"ordered":return s("div",{class:"md-line md-ordered",children:[s("span",{class:"md-marker",children:e.marker}),s("span",{children:ee(e.inline)})]},t);case"line":return s("div",{class:"md-line",children:ee(e.inline)},t)}}function te({text:e}){let t=ie(()=>At(e),[e]);return s("div",{class:"md",children:t.map(sn)})}var an=new Set(["blue","wathet","turquoise","green","yellow","orange","red","carmine","violet","purple","indigo","grey"]),Ot=Be({onAction:null,busy:!1,onMissing:()=>{}}),Me=Be(null);function xe(e){return j(e.tag)??""}function ln(e){let t={},n=[],o=i=>{for(let r of i){let l=V(r);if(!l)continue;let d=j(l.name),p=xe(l);p==="input"&&d?(t[d]=j(l.default_value)??"",l.required===!0&&n.push(d)):p==="checker"&&d&&(t[d]=l.checked===!0),o(W(l.elements)),o(W(l.columns))}};return o(e),{values:t,required:n}}function Ft({node:e}){let t=be(Ot),n=be(Me),o=se(e.text)||"按钮",i=j(e.type)??"default",r=`pod-btn pod-btn-${i==="primary"||i==="danger"?i:"default"}`,l=V(e.multi_url),d=j(e.url)??j(l?.pc_url)??j(l?.url);if(d){let b=ye(d);return b?s("a",{class:r,href:b,target:"_blank",rel:"noopener noreferrer",children:o}):null}let p=V(e.value);if(!p||!t.onAction)return s("button",{type:"button",class:r,disabled:!0,children:o});let c=j(e.action_type)==="form_submit"&&n!==null,f=()=>{if(t.onAction){if(c&&n){if(n.required.filter(a=>!String(n.values[a]??"").trim()).length){t.onMissing("先把输入框填上再提交");return}t.onAction(p,{...n.values});return}t.onAction(p,null)}};return s("button",{type:"button",class:r,disabled:t.busy,onClick:f,children:o})}function dn({node:e}){let t=be(Me),n=j(e.name)??"",o=se(e.placeholder),i=$e(e.max_length)??void 0,r=j(e.input_type)==="multiline_text",l=t?String(t.values[n]??""):"",d=p=>t?.set(n,p.currentTarget.value);return r?s("textarea",{class:"pod-input",rows:$e(e.rows)??2,placeholder:o,maxLength:i,value:l,onInput:d}):s("input",{class:"pod-input",type:"text",placeholder:o,maxLength:i,value:l,onInput:d})}function cn({node:e}){let t=be(Me),n=j(e.name)??"",[o,i]=y(e.checked===!0),r=t?t.values[n]===!0:o;return s("label",{class:`pod-checker${r?" is-checked":""}`,children:[s("input",{type:"checkbox",checked:r,onChange:()=>t?t.set(n,!r):i(!r)}),s("span",{class:"pod-checker-text",children:s(te,{text:se(e.text)})})]})}function pn({node:e}){let t=W(e.elements),n=ie(()=>ln(t),[e]),[o,i]=y(n.values),r={values:o,set:(l,d)=>i(p=>({...p,[l]:d})),required:n.required};return s(Me.Provider,{value:r,children:s("div",{class:"pod-form",children:je(t)})})}function Et({node:e}){let t=j(e.img_key);if(!t)return null;let n=Pt(t),o=se(e.alt);return s("a",{class:"pod-img",href:n,target:"_blank",rel:"noopener noreferrer",title:"点开看大图",children:s("img",{src:n,alt:o,loading:"lazy"})})}function un({node:e}){let t=W(e.columns).map(V).filter(n=>n!==null);return s("div",{class:`pod-cols${t.length>2?" is-many":""}`,children:t.map((n,o)=>s("div",{class:"pod-col",style:{flexGrow:$e(n.weight)??1},children:je(W(n.elements))},o))})}function fn({node:e}){return s("div",{class:"pod-note",children:W(e.elements).map((t,n)=>{let o=V(t);return o?xe(o)==="img"?s(Et,{node:o},n):s(te,{text:se(o)},n):null})})}function _n({node:e}){switch(xe(e)){case"markdown":case"lark_md":case"plain_text":return s(te,{text:j(e.content)??""});case"hr":return s("hr",{class:"pod-hr"});case"note":return s(fn,{node:e});case"img":return s(Et,{node:e});case"column_set":return s(un,{node:e});case"column":return s("div",{class:"pod-col",children:je(W(e.elements))});case"action":return s("div",{class:"pod-actions",children:W(e.actions).map((t,n)=>{let o=V(t);return o&&xe(o)==="button"?s(Ft,{node:o},n):null})});case"button":return s("div",{class:"pod-actions",children:s(Ft,{node:e})});case"form":return s(pn,{node:e});case"input":return s(dn,{node:e});case"checker":return s(cn,{node:e});case"fallback_text":return null;default:return s("div",{class:"pod-unknown",children:["（网页还不会显示这种卡片元素：",xe(e)||"无名","）"]})}}function je(e){return e.map((t,n)=>{let o=V(t);return o?s(_n,{node:o},n):null})}function le({card:e,onAction:t=null,busy:n=!1,onMissing:o=()=>{}}){let i=V(e.header),r=se(i?.title),l=j(i?.template)??"blue",d=ie(()=>({onAction:t,busy:n,onMissing:o}),[t,n,o]);return s(Ot.Provider,{value:d,children:s("article",{class:`pod-card tpl-${an.has(l)?l:"blue"}${n?" is-busy":""}`,children:[r?s("header",{class:"pod-card-header",children:r}):null,s("div",{class:"pod-card-body",children:je(W(e.elements))})]})})}function ue(e){window.location.assign(`/workspace/agents/${encodeURIComponent(e)}/chats/new`)}var mn=4e3;function fe(){let[e,t]=y([]),n=B(1),o=B([]);G(()=>()=>{for(let r of o.current)window.clearTimeout(r)},[]);let i=H(r=>{if(!r||!r.content)return;let l=n.current++;t(d=>[...d.slice(-3),{...r,id:l}]),o.current.push(window.setTimeout(()=>t(d=>d.filter(p=>p.id!==l)),mn))},[]);return{toasts:e,push:i}}function _e({toasts:e}){return e.length?s("div",{class:"pod-toasts",role:"status",children:e.map(t=>s("div",{class:`pod-toast pod-toast-${t.type}`,children:t.content},t.id))}):null}function Q({text:e,tone:t="muted"}){return s("p",{class:`pod-status pod-status-${t}`,children:e})}var gn=new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:!1});function $t(e){let t=new Date(e);return Number.isNaN(t.getTime())?e:gn.format(t).replace(/\//g,"-")}function Mt(e){return e===null?"":e<1024?`${e}B`:e<1024*1024?`${(e/1024).toFixed(0)}KB`:`${(e/1024/1024).toFixed(1)}MB`}function U(e){return e instanceof Error?e.message:String(e)}function q(e){return e instanceof DOMException&&e.name==="AbortError"}function de(e){let t=e.toast??null;return t&&e.card&&t.type==="info"?null:t}var jt=15e3,hn=6e4,Ge="pod-web.notify",Qe=3,bn=[{id:"all",label:"全部"},{id:"group",label:"推送群"},{id:"mine",label:"我的"}],Dt={group:"推送群",user:"发给我",chat:"其他会话"};function Rt(){return typeof Notification<"u"&&Notification.permission==="granted"}function vn(e){if(Rt()){for(let t of e.slice(0,Qe))new Notification(t.title||t.kind,{body:`${t.kind} · ${Dt[t.audience]}`,tag:`pod-push-${t.id}`});e.length>Qe&&new Notification(`还有 ${e.length-Qe} 条新推送`,{body:"打开「POD 推送」看",tag:"pod-push-more"})}}function yn(e,t){let n=new Set(t.map(o=>o.id));return[...e.filter(o=>!n.has(o.id)),...t]}function Jt({context:e}){let[t,n]=y("all"),[o,i]=y(""),[r,l]=y(""),[d,p]=y(""),[c,f]=y([]),[b,a]=y([]),[u,v]=y(!1),[x,k]=y(!0),[C,m]=y(null),[h,S]=y(()=>localStorage.getItem(Ge)==="1"&&Rt()),[P,N]=y({}),[ne,J]=y(null),{toasts:Z,push:F}=fe(),z=B([]),g=B(h);z.current=c,g.current=h,G(()=>{let _=window.setTimeout(()=>p(r.trim()),400);return()=>window.clearTimeout(_)},[r]);let A={scope:t,kind:o||void 0,q:d||void 0};G(()=>{let _=new AbortController,O=()=>_.abort();e.signal.addEventListener("abort",O),k(!0),m(null),R.feed(A,_.signal).then(L=>{f(L.items),v(L.has_more)}).catch(L=>{q(L)||m(U(L))}).finally(()=>k(!1)),R.kinds(t,_.signal).then(L=>a(L.kinds)).catch(()=>{});let E=0,M=async()=>{try{let L=z.current[0]?.id??0,me=await R.feed({...A,after:L},_.signal);me.items.length&&(f(Ut=>yn(me.items,Ut)),g.current&&document.visibilityState!=="visible"&&vn(me.items))}catch{}_.signal.aborted||(E=window.setTimeout(M,document.visibilityState==="visible"?jt:hn))};return E=window.setTimeout(M,jt),()=>{window.clearTimeout(E),_.abort(),e.signal.removeEventListener("abort",O)}},[t,o,d]);let T=async()=>{let _=c[c.length-1];if(_){k(!0);try{let O=await R.feed({...A,before:_.id},e.signal);f(E=>[...E,...O.items.filter(M=>!E.some(L=>L.id===M.id))]),v(O.has_more)}catch(O){q(O)||F({type:"error",content:U(O)})}finally{k(!1)}}},D=async()=>{if(h){localStorage.removeItem(Ge),S(!1);return}if(typeof Notification>"u"){F({type:"warning",content:"这个浏览器不支持通知"});return}if((Notification.permission==="default"?await Notification.requestPermission():Notification.permission)!=="granted"){F({type:"warning",content:"浏览器没允许通知：在地址栏左边的站点设置里打开"});return}localStorage.setItem(Ge,"1"),S(!0),F({type:"success",content:"开了：这个页面开着时，新推送会弹浏览器通知"})},oe=H(async(_,O,E)=>{J(_);try{let M=await R.action(O,E,e.signal);if(F(de(M)),M.open_chat){ue(M.open_chat);return}let L=M.card;L&&N(me=>({...me,[_]:L}))}catch(M){q(M)||F({type:"error",content:U(M)})}finally{J(null)}},[e.signal,F]);return s("div",{class:"pod-page pod-feed",children:[s("div",{class:"pod-toolbar",children:[s("div",{class:"pod-tabs",role:"tablist",children:bn.map(_=>s("button",{type:"button",role:"tab","aria-selected":t===_.id,class:`pod-tab${t===_.id?" is-active":""}`,onClick:()=>n(_.id),children:_.label},_.id))}),s("input",{class:"pod-input pod-search",type:"search",placeholder:"搜货号、编号、标题",value:r,maxLength:40,onInput:_=>l(_.currentTarget.value)}),s("button",{type:"button",class:`pod-btn ${h?"pod-btn-primary":"pod-btn-default"}`,onClick:()=>{D()},children:h?"新推送提醒：开":"新推送提醒：关"})]}),b.length?s("div",{class:"pod-chips",children:[s("button",{type:"button",class:`pod-chip${o===""?" is-active":""}`,onClick:()=>i(""),children:"全部类型"}),b.map(_=>s("button",{type:"button",class:`pod-chip${o===_.kind?" is-active":""}`,onClick:()=>i(o===_.kind?"":_.kind),children:[_.kind," ",_.count]},_.kind))]}):null,C?s(Q,{tone:"error",text:C}):null,!C&&!x&&c.length===0?s(Q,{text:t==="mine"?"还没有只发给你的推送（规格图、定制成图这类做好后会出现在这里）":"这里还没有推送"}):null,s("ol",{class:"feed-list",children:c.map(_=>s("li",{class:"feed-item",children:[s("div",{class:"feed-meta",children:[s("span",{class:"feed-kind",children:_.kind}),s("span",{children:Dt[_.audience]}),s("time",{dateTime:_.ts,children:$t(_.ts)}),_.ok?null:s("span",{class:"feed-failed",children:["飞书没发出去：",_.error??"原因不明"]})]}),s(xn,{item:_,busy:ne===_.id,onAction:(O,E)=>{oe(_.id,O,E)},onMissing:O=>F({type:"warning",content:O})}),P[_.id]?s("div",{class:"feed-result",children:s(le,{card:P[_.id]??{},onAction:(O,E)=>{oe(_.id,O,E)},busy:ne===_.id})}):null]},_.id))}),u?s("div",{class:"pod-more",children:s("button",{type:"button",class:"pod-btn pod-btn-default",disabled:x,onClick:()=>{T()},children:x?"加载中…":"更早的推送"})}):null,x&&c.length===0&&!C?s(Q,{text:"正在加载推送…"}):null,s(_e,{toasts:Z})]})}function xn({item:e,busy:t,onAction:n,onMissing:o}){if(e.msg_type==="interactive")return s(le,{card:e.content,onAction:n,busy:t,onMissing:o});if(e.msg_type==="file"&&e.file){let i=e.file.key;return s("div",{class:"pod-card tpl-grey feed-file",children:[s("span",{class:"feed-file-label",children:"文件"}),i?s("a",{href:It(i),download:e.file.name,children:e.file.name}):s("span",{children:e.file.name}),s("span",{class:"feed-file-size",children:Mt(e.file.size)})]})}return s("div",{class:"pod-card tpl-grey",children:s("div",{class:"pod-card-body",children:s(te,{text:j(e.content.text)??e.title})})})}var kn=["FLRP2384","规格图 FLRP2384","销量","今日销量","排队","我的排队","定制 FLRP2384 50x60 Emma"],wn=20;function Lt({context:e}){let[t,n]=y(null),[o,i]=y(""),[r,l]=y(!1),[d,p]=y([]),[c,f]=y(null),[b,a]=y(!1),[u,v]=y(""),[x,k]=y(null),{toasts:C,push:m}=fe(),h=B(1),S=B(null);G(()=>{R.me(e.signal).then(n).catch(()=>{})},[e.signal]);let P=H((g,A)=>{let T=h.current++;p(D=>[{id:T,query:g,card:A},...D].slice(0,wn))},[]),N=async g=>{let A=g.trim();if(!(!A||r)){l(!0);try{let T=await R.quick(A,e.signal);m(de(T)),T.card&&P(A,T.card),i("")}catch(T){q(T)||m({type:"error",content:U(T)})}finally{l(!1)}}},ne=H(async(g,A)=>{l(!0);try{let T=await R.action(g,A,e.signal);if(m(de(T)),T.open_chat){ue(T.open_chat);return}T.card&&P("（卡片上的按钮）",T.card)}catch(T){q(T)||m({type:"error",content:U(T)})}finally{l(!1)}},[P,e.signal,m]),J=t?.limits??{upload_max_mb:20,upload_max_files:30,feed_page_size:30},Z=async g=>{let A=g.filter(oe=>oe.type.startsWith("image/")||/\.(png|jpe?g|gif|webp)$/i.test(oe.name));if(!A.length){m({type:"warning",content:"没有图片：只收 PNG / JPG / GIF / WEBP"});return}let T=A.slice(0,J.upload_max_files);A.length>T.length&&m({type:"warning",content:`一次最多 ${J.upload_max_files} 张，先传前 ${T.length} 张`});let D={total:T.length,done:0,created:[],existing:[],problems:[]};f({...D});for(let[oe,_]of T.entries()){let O=oe+1;if(_.size>J.upload_max_mb*1e6)D.problems.push(`第 ${O} 张（${_.name}）超过 ${J.upload_max_mb}MB`);else try{let E=await R.intake(_,O,T.length,e.signal);D.created.push(...E.created),D.existing.push(...E.existing);for(let M of E.failed??[])D.problems.push(`第 ${M.position} 张（${_.name}）：${M.reason}`);for(let M of E.not_started??[])D.problems.push(`${M.seed_id} 已登记，但拆解没开始（${M.reason}）：可以在 POD 对话里说「${M.seed_id} 重新拆解」`)}catch(E){if(q(E))return;D.problems.push(`第 ${O} 张（${_.name}）：${U(E)}`)}D.done=O,f({...D,created:[...D.created],existing:[...D.existing],problems:[...D.problems]})}},F=g=>{g.preventDefault(),a(!1),Z(Array.from(g.dataTransfer?.files??[]))},z=async()=>{if(!x||!u.trim()||r){m({type:"warning",content:"要先选照片，再写「定制 货号 尺寸 名字」"});return}l(!0);try{let g=await R.customPhoto(u.trim(),x,e.signal);g.card&&P(`${u.trim()}（照片）`,g.card),k(null),v("")}catch(g){q(g)||m({type:"error",content:U(g)})}finally{l(!1)}};return s("div",{class:"pod-page pod-quick",children:[t&&!t.bound?s(Q,{tone:"error",text:"你的账号还没绑定飞书：规格图、定制、传图这些要记在飞书账号名下，先在飞书机器人单聊里用 /connect 绑定"}):null,s("section",{class:"pod-panel",children:[s("h2",{class:"pod-panel-title",children:"快捷命令"}),s("form",{class:"pod-quick-form",onSubmit:g=>{g.preventDefault(),N(o)},children:[s("input",{class:"pod-input",type:"text",placeholder:"和飞书单聊一样写：FLRP2384、规格图 A B C、销量、排队、定制 货号 尺寸 内容",value:o,maxLength:500,onInput:g=>i(g.currentTarget.value)}),s("button",{type:"submit",class:"pod-btn pod-btn-primary",disabled:r||!o.trim(),children:r?"处理中…":"发送"})]}),s("div",{class:"pod-chips",children:kn.map(g=>s("button",{type:"button",class:"pod-chip",onClick:()=>i(g),children:g},g))}),s("p",{class:"pod-hint",children:"规格图、定制成图做好后只发给你：飞书单聊照样收到，也会出现在「POD 推送 · 我的」。"})]}),s("section",{class:"pod-panel",children:[s("h2",{class:"pod-panel-title",children:"上传参考图"}),s("div",{class:`pod-drop${b?" is-dragging":""}`,onDragOver:g=>{g.preventDefault(),a(!0)},onDragLeave:()=>a(!1),onDrop:F,onClick:()=>S.current?.click(),role:"button",tabIndex:0,children:["把参考图拖到这里，或点这里选图（一次最多 ",J.upload_max_files," 张，每张不超过 ",J.upload_max_mb,"MB）。和在飞书单聊里只发图一样：登记后自动拆解、策划、出图，图出好进候选表。",s("input",{ref:S,type:"file",accept:"image/png,image/jpeg,image/gif,image/webp",multiple:!0,hidden:!0,onChange:g=>{let A=g.currentTarget;Z(Array.from(A.files??[])),A.value=""}})]}),c?s(Cn,{state:c}):null]}),s("section",{class:"pod-panel",children:[s("h2",{class:"pod-panel-title",children:"照片定制"}),s("div",{class:"pod-photo-form",children:[s("input",{class:"pod-input",type:"text",placeholder:"定制 货号 尺寸 名字，如：定制 LMT0084 40x50 Max",value:u,maxLength:200,onInput:g=>v(g.currentTarget.value)}),s("label",{class:"pod-btn pod-btn-default pod-file-pick",children:[x?`照片：${x.name}`:"选客户照片",s("input",{type:"file",accept:"image/png,image/jpeg,image/gif,image/webp",hidden:!0,onChange:g=>k(g.currentTarget.files?.[0]??null)})]}),s("button",{type:"button",class:"pod-btn pod-btn-primary",disabled:r||!x||!u.trim(),onClick:()=>{z()},children:"做定制成图"})]})]}),d.length?s("section",{class:"pod-results",children:d.map(g=>s("div",{class:"pod-result",children:[s("div",{class:"pod-result-query",children:g.query}),s(le,{card:g.card,onAction:(A,T)=>{ne(A,T)},busy:r,onMissing:A=>m({type:"warning",content:A})})]},g.id))}):null,s(_e,{toasts:C})]})}function Cn({state:e}){let t=[];t.push(e.done<e.total?`正在传第 ${e.done+1} / ${e.total} 张…`:`${e.total} 张都传完了`),e.created.length&&t.push(`已登记 **${e.created.join("、")}**，后台在拆解：拆完自动策划裂变方向、直接出图，图出好进候选表。`),e.existing.length&&t.push(`${e.existing.join("、")} 之前登记过同一张图，没有重复登记。`);for(let n of e.problems)t.push(`- ${n}`);return s("div",{class:"pod-card tpl-blue pod-upload-summary",children:s("div",{class:"pod-card-body",children:s(te,{text:t.join(`
`)})})})}var Tn=20;function Nt({context:e}){let[t,n]=y(null),[o,i]=y(0),[r,l]=y([]),[d,p]=y(!1),[c,f]=y(null),{toasts:b,push:a}=fe(),u=B(null),v=H((h,S)=>{let P=u.current;S&&P&&l(N=>[...N.slice(-(Tn-1)),P]),u.current=h,n(h),i(N=>N+1)},[]),x=H((h,S)=>{if(a(de(h)),h.open_chat){ue(h.open_chat);return}h.card&&v(h.card,S)},[a,v]),k=H(async h=>{p(!0),f(null);try{x(await R.dashboard(e.signal),h)}catch(S){q(S)||f(U(S))}finally{p(!1)}},[x,e.signal]);G(()=>{k(!1)},[k]);let C=H(async(h,S)=>{p(!0);try{x(await R.action(h,S,e.signal),!0)}catch(P){q(P)||a({type:"error",content:U(P)})}finally{p(!1)}},[x,e.signal,a]);return s("div",{class:"pod-page pod-workbench",children:[s("div",{class:"pod-toolbar",children:[s("button",{type:"button",class:"pod-btn pod-btn-default",onClick:()=>{let h=[...r],S=h.pop();S&&(l(h),u.current=S,n(S),i(P=>P+1))},disabled:d||r.length===0,children:"上一张"}),s("button",{type:"button",class:"pod-btn pod-btn-default",onClick:()=>{k(!0)},disabled:d,children:"工作台首页"}),d?s("span",{class:"pod-busy",children:"处理中…"}):null,s("span",{class:"pod-hint",children:"按钮和飞书工作台一样；做完的结果照旧发飞书，只发给本人的也会出现在「POD 推送 · 我的」"})]}),c?s(Q,{tone:"error",text:c}):null,t?s(le,{card:t,onAction:(h,S)=>{C(h,S)},busy:d,onMissing:h=>a({type:"warning",content:h})},o):c?null:s(Q,{text:"正在打开工作台…"}),s(_e,{toasts:b})]})}var Ht=`/* POD 网页端：沿用宿主（DeerFlow）的主题变量，自定义属性会穿过 Shadow DOM 继承下来，明暗主题跟着走 */
.pod-root {
  --pod-bg: var(--card, #fff);
  --pod-fg: var(--foreground, #1f1f1f);
  --pod-muted: var(--muted-foreground, #737373);
  --pod-soft: var(--muted, #f5f5f4);
  --pod-border: var(--border, #e7e5e4);
  --pod-primary: var(--primary, #111);
  --pod-primary-fg: var(--primary-foreground, #fafafa);
  --pod-danger: var(--destructive, #dc2626);
  --pod-radius: var(--radius, 10px);
  --pod-blue: #3370ff;
  --pod-green: #2ea121;
  --pod-orange: #f08a24;
  --pod-red: #f54a45;
  --pod-grey: #8f959e;
  --pod-purple: #7f3bf5;
  color: var(--pod-fg);
  font-size: 14px;
  line-height: 1.6;
}

.pod-root *,
.pod-root *::before,
.pod-root *::after {
  box-sizing: border-box;
}

.pod-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 880px;
}

/* 工具条 / 标签 / 筛选 */
.pod-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.pod-tabs {
  display: inline-flex;
  padding: 3px;
  gap: 2px;
  border: 1px solid var(--pod-border);
  border-radius: var(--pod-radius);
  background: var(--pod-soft);
}

.pod-tab {
  border: 0;
  background: transparent;
  color: var(--pod-muted);
  padding: 4px 14px;
  border-radius: calc(var(--pod-radius) - 3px);
  font: inherit;
  cursor: pointer;
}

.pod-tab.is-active {
  background: var(--pod-bg);
  color: var(--pod-fg);
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
}

.pod-search {
  flex: 1 1 200px;
  min-width: 160px;
}

.pod-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pod-chip {
  border: 1px solid var(--pod-border);
  background: var(--pod-bg);
  color: var(--pod-fg);
  border-radius: 999px;
  padding: 2px 10px;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.pod-chip.is-active {
  background: var(--pod-primary);
  border-color: var(--pod-primary);
  color: var(--pod-primary-fg);
}

.pod-hint {
  color: var(--pod-muted);
  font-size: 12px;
  margin: 0;
}

.pod-busy {
  color: var(--pod-muted);
  font-size: 12px;
}

.pod-status {
  margin: 8px 0;
  color: var(--pod-muted);
}

.pod-status-error {
  color: var(--pod-danger);
}

/* 按钮与输入框 */
.pod-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 4px 12px;
  border-radius: calc(var(--pod-radius) - 2px);
  border: 1px solid var(--pod-border);
  background: var(--pod-bg);
  color: var(--pod-fg);
  font: inherit;
  font-size: 13px;
  text-decoration: none;
  cursor: pointer;
  white-space: nowrap;
}

.pod-btn:hover:not(:disabled) {
  background: var(--pod-soft);
}

.pod-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.pod-btn-primary {
  background: var(--pod-primary);
  border-color: var(--pod-primary);
  color: var(--pod-primary-fg);
}

.pod-btn-primary:hover:not(:disabled) {
  background: var(--pod-primary);
  opacity: 0.88;
}

.pod-btn-danger {
  color: var(--pod-danger);
  border-color: color-mix(in oklch, var(--pod-danger) 40%, transparent);
}

.pod-input {
  width: 100%;
  min-height: 34px;
  padding: 6px 10px;
  border: 1px solid var(--pod-border);
  border-radius: calc(var(--pod-radius) - 2px);
  background: var(--pod-bg);
  color: var(--pod-fg);
  font: inherit;
  resize: vertical;
}

.pod-input:focus,
.pod-btn:focus-visible,
.pod-tab:focus-visible,
.pod-chip:focus-visible {
  outline: 2px solid var(--ring, var(--pod-blue));
  outline-offset: 1px;
}

/* 飞书卡片 */
.pod-card {
  --tpl: var(--pod-blue);
  border: 1px solid var(--pod-border);
  border-radius: var(--pod-radius);
  background: var(--pod-bg);
  overflow: hidden;
}

.pod-card.is-busy {
  opacity: 0.7;
}

.tpl-blue,
.tpl-wathet,
.tpl-indigo {
  --tpl: var(--pod-blue);
}

.tpl-turquoise,
.tpl-green {
  --tpl: var(--pod-green);
}

.tpl-yellow,
.tpl-orange {
  --tpl: var(--pod-orange);
}

.tpl-red,
.tpl-carmine {
  --tpl: var(--pod-red);
}

.tpl-violet,
.tpl-purple {
  --tpl: var(--pod-purple);
}

.tpl-grey {
  --tpl: var(--pod-grey);
}

.pod-card-header {
  padding: 10px 16px;
  font-weight: 600;
  font-size: 15px;
  border-bottom: 1px solid var(--pod-border);
  background: color-mix(in oklch, var(--tpl) 12%, var(--pod-bg));
  border-left: 4px solid var(--tpl);
}

.pod-card-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 16px;
  min-width: 0;
}

.pod-hr {
  border: 0;
  border-top: 1px solid var(--pod-border);
  margin: 2px 0;
  width: 100%;
}

.pod-note {
  color: var(--pod-muted);
  font-size: 12px;
}

.pod-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pod-cols {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.pod-cols.is-many {
  flex-wrap: wrap;
}

.pod-cols.is-many > .pod-col {
  flex: 1 1 160px;
}

.pod-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1 1 0;
  min-width: 0;
}

.pod-img {
  display: block;
  border-radius: calc(var(--pod-radius) - 4px);
  overflow: hidden;
  background: var(--pod-soft);
}

.pod-img img {
  display: block;
  width: 100%;
  max-height: 420px;
  object-fit: contain;
}

.pod-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px dashed var(--pod-border);
  border-radius: calc(var(--pod-radius) - 2px);
}

.pod-checker {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  cursor: pointer;
}

.pod-checker input {
  margin-top: 5px;
}

.pod-checker-text {
  flex: 1;
  min-width: 0;
}

.pod-unknown {
  color: var(--pod-muted);
  font-size: 12px;
}

/* markdown */
.md {
  overflow-wrap: anywhere;
}

.md-line {
  min-height: 1.6em;
}

.md-bullet {
  position: relative;
  padding-left: 14px;
}

.md-bullet::before {
  content: "•";
  position: absolute;
  left: 2px;
  color: var(--pod-muted);
}

.md-ordered {
  display: flex;
  gap: 6px;
}

.md-marker {
  color: var(--pod-muted);
}

.md-gap {
  height: 6px;
}

.md code {
  padding: 0 4px;
  border-radius: 4px;
  background: var(--pod-soft);
  font-size: 12px;
}

.md a {
  color: var(--pod-blue);
}

.md-color-red,
.md-color-carmine {
  color: var(--pod-red);
}

.md-color-green,
.md-color-turquoise {
  color: var(--pod-green);
}

.md-color-orange,
.md-color-yellow {
  color: var(--pod-orange);
}

.md-color-grey {
  color: var(--pod-grey);
}

.md-color-blue,
.md-color-wathet,
.md-color-indigo {
  color: var(--pod-blue);
}

.md-color-purple,
.md-color-violet {
  color: var(--pod-purple);
}

/* 推送流 */
.feed-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.feed-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.feed-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  color: var(--pod-muted);
  font-size: 12px;
}

.feed-kind {
  padding: 0 8px;
  border-radius: 999px;
  background: var(--pod-soft);
  color: var(--pod-fg);
}

.feed-failed {
  color: var(--pod-danger);
}

.feed-file {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 10px 16px;
}

.feed-file-label {
  padding: 0 8px;
  border-radius: 4px;
  background: var(--pod-soft);
  font-size: 12px;
}

.feed-file a {
  color: var(--pod-blue);
  overflow-wrap: anywhere;
}

.feed-file-size {
  color: var(--pod-muted);
  font-size: 12px;
}

.feed-result {
  margin-left: 16px;
}

.pod-more {
  display: flex;
  justify-content: center;
}

/* 快捷页 */
.pod-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--pod-border);
  border-radius: var(--pod-radius);
  background: var(--pod-bg);
}

.pod-panel-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.pod-quick-form,
.pod-photo-form {
  display: flex;
  gap: 8px;
  align-items: center;
}

.pod-photo-form .pod-input {
  flex: 1;
}

.pod-file-pick {
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pod-drop {
  padding: 20px;
  border: 1px dashed var(--pod-border);
  border-radius: var(--pod-radius);
  color: var(--pod-muted);
  text-align: center;
  cursor: pointer;
}

.pod-drop.is-dragging {
  border-color: var(--pod-blue);
  background: color-mix(in oklch, var(--pod-blue) 8%, var(--pod-bg));
}

.pod-results {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.pod-result {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pod-result-query {
  color: var(--pod-muted);
  font-size: 12px;
}

/* 提示条 */
.pod-toasts {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 50;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: min(420px, calc(100vw - 48px));
}

.pod-toast {
  padding: 10px 14px;
  border-radius: var(--pod-radius);
  border: 1px solid var(--pod-border);
  background: var(--pod-bg);
  box-shadow: 0 6px 24px rgb(0 0 0 / 12%);
  border-left: 4px solid var(--pod-blue);
}

.pod-toast-success {
  border-left-color: var(--pod-green);
}

.pod-toast-warning {
  border-left-color: var(--pod-orange);
}

.pod-toast-error {
  border-left-color: var(--pod-red);
}

@media (max-width: 640px) {
  .pod-cols {
    flex-direction: column;
  }

  .pod-quick-form,
  .pod-photo-form {
    flex-direction: column;
    align-items: stretch;
  }

  .pod-file-pick {
    max-width: none;
  }
}
`;function Ze(e){return(t,n)=>{let o=document.createElement("style");o.textContent=Ht;let i=document.createElement("div");return i.className="pod-root",t.append(o,i),ze(s(e,{context:n}),i),{dispose(){ze(null,i),i.remove(),o.remove()}}}}var Ao={apiVersion:1,module:"pod.v1",surfaces:[{id:"feed",slot:"page",title:"POD 推送",navigation:{label:"POD pushes",labelZh:"POD 推送",icon:"bell"},mount:Ze(Jt)},{id:"workbench",slot:"page",title:"POD 工作台",navigation:{label:"POD workbench",labelZh:"POD 工作台",icon:"file-text"},mount:Ze(Nt)},{id:"quick",slot:"page",title:"POD 快捷",navigation:{label:"POD quick",labelZh:"POD 快捷",icon:"bookmark"},mount:Ze(Lt)}]};export{Ao as default};
